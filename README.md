# BioAcousticNet 桌面原型

ESP32-S3 用 INMP441 录制 3 秒单声道 WAV，通过 HTTP POST 主动上传到 Mac。Mac 先保存原始 WAV，再降噪并用 BirdNET 本地识别。网页自动刷新鸟名、置信度和原始录音播放器，展示最近 20 条识别结果。

## 在 Mac 上启动

在项目根目录运行。建议使用 Python 3.11 和 `uv`。

```sh
uv venv --python 3.11
uv pip install -r backend/requirements.txt
.venv/bin/python -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
```

在 Mac 浏览器打开 [本机看板](http://localhost:8000)。如果只做本机 WAV 测试，启动时可将 `--host` 改为 `127.0.0.1`。局域网模式无需登录即可上传和播放录音，供同一可信局域网内联调。

默认识别阈值为 60%，使用全球鸟种模型。`最近输入` 会标出低于阈值的最佳候选和分数，只有达到识别门槛的结果才保存为鸟鸣记录。可以复制 `.env.example` 为 `.env` 后调整阈值，或同时设置监测地点的 `LAT` 和 `LON`，然后重启服务。

看板显示 BirdNET 的英文名和本地学名表匹配的简体中文名。中文名参考 eBird/Clements 鸟类名录 v2026 的简体中文常用名，并保留项目已有的本地命名。[eBird 鸟名来源](https://support.ebird.org/en/support/solutions/articles/48000804865-bird-names-in-ebird)

鸟种简介来自维基百科导语，鸟照取自 Wikimedia Commons 或 iNaturalist 的开放许可照片。看板在图片和简介旁标注来源，资料首次获取后缓存在 `backend/data/species_cache/`。

最新识别的图片框宽 500px、高度最多 300px，窄屏上按 5:3 缩小。服务优先选有清楚主体的照片，定位鸟身后按 5:3 裁切并保留边缘空间。如无法安全裁切，则按原比例完整显示。精选图和署名按学名缓存到 `backend/data/species_cache/`，同种鸟再次出现时直接复用。

## 降噪和原始录音

服务把每段有效 WAV 原样保存到 `backend/data/recordings/originals/`，包括没有识别结果的片段。识别使用内存中的降噪副本，网页播放器播放原始 WAV。持续录制时，每台设备的原始 WAV 约占 2.8 GB/天，当前版本持续保留这些录音。

降噪先压低低频和持续底噪，再由本地 YAMNet 检测人声、车流和风声，在对应时段进一步衰减相关频段。杂声与鸟鸣重叠时仍可能残留。模型随项目提供，来源见 [YAMNet 模型说明](backend/data/models/README.md)。

## 先用 WAV 联调

点看板右上角「上传 WAV」，选择 1.5–15 秒的 16-bit PCM WAV，也可用脚本从长录音中截取前 3 秒上传。

```sh
.venv/bin/python scripts/test_upload.py /path/to/bird.wav
```

可使用 BirdNET 官方仓库的 [soundscape.wav 示例录音](https://github.com/birdnet-team/birdnet/blob/main/example/soundscape.wav)，添加 `--start 9` 截取包含家朱雀的片段。测试上传会更新波形和识别结果。硬件在线状态由带 `X-Device-Id` 的设备上传更新。

## 连接 ESP32-S3 和 INMP441

首次安装 ESP32 开发板支持时，在 Arduino IDE 的「设置 → 附加开发板管理器网址」添加 `https://espressif.github.io/arduino-esp32/package_esp32_index.json`。[Espressif 安装说明](https://docs.espressif.com/projects/arduino-esp32/en/latest/installing.html)

| INMP441 | ESP32-S3 | 本次母对母线颜色 |
| --- | --- | --- |
| VDD | 3V3 | 红色 |
| GND | GND | 橙色 |
| L/R | GND（左声道） | 黄色 |
| SCK | GPIO 4 | 蓝色 |
| WS | GPIO 5 | 绿色 |
| SD | GPIO 6 | 棕色 |

1. 在 `firmware/esp32s3_bird_node/config.h` 中填写 2.4 GHz Wi-Fi 和 `SERVER_URL`。若文件还没有，先从同目录的 `config.h.example` 复制一份。服务器地址填 Mac 的局域网 IP，例如 `http://192.168.1.100:8000/api/upload`。Mac 和 ESP32-S3 需在同一局域网。
2. 在 Arduino IDE 2 的开发板管理器安装 **esp32 by Espressif Systems** 3.3.7，然后打开 `esp32s3_bird_node.ino`。选择 `ESP32S3 Dev Module`、`Flash Size: 16MB` 和 `PSRAM: OPI PSRAM`。用支持数据传输的 USB 线接板上标记 **UART** 的接口，选择接线后出现的串口，点击「上传」。若卡在 `Connecting...`，按住 BOOT，按一下 RESET，再松开 BOOT 后重试。[Arduino IDE 烧录指南](https://docs.arduino.cc/software/ide-v2/tutorials/getting-started/ide-v2-uploading-a-sketch/) · [Espressif 开发板指南](https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32s3/esp32-s3-devkitc-1/user_guide_v1.1.html)
3. 打开 115200 波特的串口监视器。预期看到 `Upload HTTP status: 200`，看板显示「设备在线」。把鸟鸣录音放在麦克风旁播放，查看识别结果并点击播放获取板子实际录到的声音。

## 连续录音和上传重试

ESP32 持续采样并每 3 秒生成一段 16 kHz、16-bit 单声道 WAV。上传任务独立运行，按录制顺序逐段 POST。Wi-Fi 断开、请求超时、HTTP 408、429 或 5xx 时，等待约 1 秒重试，等待时间逐次翻倍，最多 30 秒。服务明确拒绝的其他请求会跳过，串口会记录状态码。

待传队列放在 OPI PSRAM，最多缓存 60 段，约 3 分钟。满了就覆盖最旧的待传片段。掉电或重启会清空板上的待传队列，已经保存到 Mac 的录音可继续回放。

服务接口使用 `POST /api/upload`（原始 `audio/wav` 请求体）、`GET /api/status` 和 `GET /api/recordings/<id>.wav`。ESP32 为每段 WAV 生成一个 UUID，重试沿用 `X-Clip-Id`。Mac 用这个 ID 去重保存的原始 WAV，并复用已保存的识别结果。网页手动上传 WAV 仍可直接使用。
