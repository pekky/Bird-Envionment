#include <Arduino.h>
#include <ESP_I2S.h>
#include <HTTPClient.h>
#include <WiFi.h>
#include <esp_heap_caps.h>
#include <esp_random.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
#include <freertos/task.h>
#include <new>

#include "clip_ring.h"
#include "config.h"

constexpr uint32_t SAMPLE_RATE = 16000;
constexpr size_t SAMPLE_COUNT = SAMPLE_RATE * 3;
constexpr size_t READ_FRAMES = 256;
constexpr size_t QUEUE_CAPACITY = 60;
constexpr uint32_t FIRST_RETRY_MS = 1000;
constexpr uint32_t MAX_RETRY_MS = 30000;

struct WavHeader {
  char riff[4];
  uint32_t riffSize;
  char wave[4];
  char fmt[4];
  uint32_t fmtSize;
  uint16_t format;
  uint16_t channels;
  uint32_t rate;
  uint32_t byteRate;
  uint16_t blockAlign;
  uint16_t bitsPerSample;
  char data[4];
  uint32_t dataSize;
};

struct WavClip {
  WavHeader header;
  int16_t samples[SAMPLE_COUNT];
};

struct QueuedClip {
  WavClip wav;
  char id[37];
};

struct AudioBuffers {
  ClipRing<QueuedClip, QUEUE_CAPACITY> pending;
  QueuedClip captured;
  QueuedClip sending;
};

static_assert(sizeof(WavHeader) == 44, "Unexpected PCM WAV header size");
static_assert(sizeof(WavClip) == 44 + SAMPLE_COUNT * 2, "Unexpected WAV size");

constexpr WavHeader WAV_HEADER = {
  {'R', 'I', 'F', 'F'}, sizeof(WavClip) - 8,
  {'W', 'A', 'V', 'E'}, {'f', 'm', 't', ' '}, 16,
  1, 1, SAMPLE_RATE, SAMPLE_RATE * 2, 2, 16,
  {'d', 'a', 't', 'a'}, SAMPLE_COUNT * 2
};

I2SClass microphone;
AudioBuffers *audio = nullptr;
SemaphoreHandle_t queueMutex = nullptr;
TaskHandle_t uploader = nullptr;
bool microphoneRunning = false;

void makeClipId(char (&id)[37]) {
  uint8_t bytes[16];
  esp_fill_random(bytes, sizeof(bytes));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const char *hex = "0123456789abcdef";
  size_t index = 0;
  for (size_t i = 0; i < sizeof(bytes); ++i) {
    if (i == 4 || i == 6 || i == 8 || i == 10) {
      id[index++] = '-';
    }
    id[index++] = hex[bytes[i] >> 4];
    id[index++] = hex[bytes[i] & 0x0f];
  }
  id[index] = '\0';
}

bool connectWifi() {
  if (WiFi.status() == WL_CONNECTED) {
    return true;
  }
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  const unsigned long started = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - started < 10000) {
    delay(250);
  }
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("Wi-Fi connection timed out");
    return false;
  }
  Serial.print("Connected: ");
  Serial.println(WiFi.localIP());
  return true;
}

void logWifiDisconnect(arduino_event_id_t, arduino_event_info_t info) {
  Serial.printf("Wi-Fi disconnected, reason %u\n",
                static_cast<unsigned>(info.wifi_sta_disconnected.reason));
}

bool capture(WavClip &clip, uint32_t &peak) {
  // INMP441 transmits 24-bit samples in a two-slot, 32-bit I2S frame.
  int32_t stereo[READ_FRAMES * 2];
  for (size_t offset = 0; offset < SAMPLE_COUNT; offset += READ_FRAMES) {
    const size_t frames = min(READ_FRAMES, SAMPLE_COUNT - offset);
    const size_t bytes = frames * 2 * sizeof(int32_t);
    if (microphone.readBytes(reinterpret_cast<char *>(stereo), bytes) != bytes) {
      return false;
    }
    for (size_t i = 0; i < frames; ++i) {
      // L/R is wired to GND, so the first slot holds the audio.
      const int32_t sample = stereo[2 * i] >> 16;
      clip.samples[offset + i] = static_cast<int16_t>(sample);
      peak = max(peak, static_cast<uint32_t>(abs(sample)));
    }
  }
  return true;
}

int postClip(QueuedClip &clip) {
  WiFiClient client;
  HTTPClient http;
  http.setConnectTimeout(3000);
  http.setTimeout(20000);
  if (!http.begin(client, SERVER_URL)) {
    Serial.println("Invalid SERVER_URL");
    return 400;
  }
  http.addHeader("Content-Type", "audio/wav");
  http.addHeader("X-Device-Id", DEVICE_ID);
  http.addHeader("X-Clip-Id", clip.id);
  const int status = http.POST(reinterpret_cast<uint8_t *>(&clip.wav), sizeof(WavClip));
  http.end();
  return status;
}

bool shouldRetry(int status) {
  return status <= 0 || status == 408 || status == 429 || status >= 500;
}

void uploadClips(void *) {
  uint32_t retryMs = FIRST_RETRY_MS;
  for (;;) {
    xSemaphoreTake(queueMutex, portMAX_DELAY);
    const bool available = audio->pending.copyOldest(audio->sending);
    xSemaphoreGive(queueMutex);
    if (!available) {
      ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
      continue;
    }

    const int status = connectWifi() ? postClip(audio->sending) : 0;
    Serial.printf("Upload HTTP status: %d (%s)\n", status, audio->sending.id);
    if (shouldRetry(status)) {
      const uint32_t waitMs = min(MAX_RETRY_MS, retryMs + esp_random() % 251);
      Serial.printf("Upload retry in %lu ms\n", static_cast<unsigned long>(waitMs));
      vTaskDelay(pdMS_TO_TICKS(waitMs));
      retryMs = min(MAX_RETRY_MS, retryMs * 2);
      continue;
    }

    if (status < 200 || status >= 300) {
      Serial.printf("Discarding rejected clip (%s)\n", audio->sending.id);
    }
    xSemaphoreTake(queueMutex, portMAX_DELAY);
    audio->pending.acknowledge(audio->sending.id);
    xSemaphoreGive(queueMutex);
    retryMs = FIRST_RETRY_MS;
  }
}

void setup() {
  Serial.begin(115200);
  void *memory = heap_caps_malloc(sizeof(AudioBuffers), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (memory == nullptr) {
    Serial.println("Audio queue unavailable. Enable OPI PSRAM in board settings.");
    return;
  }
  audio = new (memory) AudioBuffers;
  audio->captured.wav.header = WAV_HEADER;
  microphone.setPins(I2S_BCLK, I2S_WS, -1, I2S_DIN);

  queueMutex = xSemaphoreCreateMutex();
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.onEvent(logWifiDisconnect, ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  if (queueMutex == nullptr ||
      xTaskCreate(uploadClips, "wav-upload", 8192, nullptr, 1, &uploader) != pdPASS) {
    Serial.println("Could not start upload worker");
    return;
  }
}

void loop() {
  if (uploader == nullptr) {
    delay(1000);
    return;
  }
  if (!microphoneRunning) {
    microphoneRunning = microphone.begin(
      I2S_MODE_STD, SAMPLE_RATE, I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_STEREO
    );
    if (!microphoneRunning) {
      Serial.println("Could not start I2S");
      microphone.end();
      delay(1000);
      return;
    }
  }
  uint32_t peak = 0;
  if (!capture(audio->captured.wav, peak)) {
    Serial.println("I2S read did not return a complete clip");
    microphone.end();
    microphoneRunning = false;
    delay(100);
    return;
  }

  makeClipId(audio->captured.id);
  xSemaphoreTake(queueMutex, portMAX_DELAY);
  const bool overwritten = audio->pending.append(audio->captured);
  xSemaphoreGive(queueMutex);
  xTaskNotifyGive(uploader);
  if (WiFi.status() != WL_CONNECTED) {
    Serial.printf("I2S peak: %lu\n", static_cast<unsigned long>(peak));
  }
  if (overwritten) {
    Serial.println("Audio queue full: replaced the oldest pending clip");
  }
}
