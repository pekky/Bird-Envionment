#pragma once

#include <stddef.h>
#include <string.h>

// The caller serializes access to the ring and performs network I/O on a copy.
template <typename Clip, size_t Capacity>
class ClipRing {
 public:
  bool append(const Clip &clip) {
    const bool full = count_ == Capacity;
    if (full) {
      discardHead();
    }
    clips_[(head_ + count_) % Capacity] = clip;
    ++count_;
    return full;
  }

  bool copyOldest(Clip &clip) const {
    if (count_ == 0) {
      return false;
    }
    clip = clips_[head_];
    return true;
  }

  void acknowledge(const char *id) {
    // An upload can finish after its clip has been overwritten.
    if (count_ > 0 && strcmp(clips_[head_].id, id) == 0) {
      discardHead();
    }
  }

 private:
  static_assert(Capacity > 0, "The clip ring must have at least one slot");

  void discardHead() {
    head_ = (head_ + 1) % Capacity;
    --count_;
  }

  Clip clips_[Capacity];
  size_t head_ = 0;
  size_t count_ = 0;
};
