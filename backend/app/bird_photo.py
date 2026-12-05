"""Find the bird in a species photo and crop around it with room to spare."""

from math import ceil
from pathlib import Path
from threading import Lock

import numpy as np
from PIL import Image

PHOTO_RATIO = (5, 3)
BIRD_CLASS = 15  # Zero-based COCO class in this SSD MobileNet model.


class BirdPhotoFramer:
    def __init__(self, model_path: Path):
        from tensorflow import lite

        self.model = lite.Interpreter(model_path=str(model_path), num_threads=1)
        self.model.allocate_tensors()
        self.input, = self.model.get_input_details()
        self.outputs = self.model.get_output_details()
        self.lock = Lock()

    def subject(self, image: Image.Image) -> tuple[float, tuple[float, ...]] | None:
        height, width = self.input["shape"][1:3]
        pixels = np.asarray(image.resize((width, height), Image.Resampling.BILINEAR))
        with self.lock:
            self.model.set_tensor(self.input["index"], pixels[None])
            self.model.invoke()
            boxes, classes, scores, count = (self.model.get_tensor(item["index"])[0] for item in self.outputs)

        birds = []
        for (top, left, bottom, right), category, confidence in zip(boxes[:int(count)], classes, scores):
            if category != BIRD_CLASS or confidence < 0.45:
                continue
            if min(top, left, 1 - bottom, 1 - right) < 0.015:
                continue  # Birds already touching the source frame may be cut off.
            area = (right - left) * (bottom - top)
            if area >= 0.045:
                birds.append((float(confidence), (float(left), float(top), float(right), float(bottom)), area))
        if not birds:
            return None

        confidence, box, area = max(birds, key=lambda item: item[2])
        left, top, right, bottom = box
        for _, (other_left, other_top, other_right, other_bottom), other_area in birds:
            separate = other_left >= right or other_right <= left or other_top >= bottom or other_bottom <= top
            if separate and other_area > 0.45 * area:
                return None
        return confidence * min(1, area / 0.22), box


def frame_photo(image: Image.Image, subject: tuple[float, ...]) -> Image.Image:
    width, height = image.size
    left, top, right, bottom = (value * length for value, length in zip(subject, (width, height, width, height)))
    ratio_width, ratio_height = PHOTO_RATIO
    largest = min(width // ratio_width, height // ratio_height)
    # Leave space between the detected bird and each crop edge, including beak and tail.
    needed = ceil(1.48 * max((right - left) / ratio_width, (bottom - top) / ratio_height))
    units = min(largest, max(needed, 100))
    crop_width, crop_height = units * ratio_width, units * ratio_height
    x = max(0, min(width - crop_width, round((left + right - crop_width) / 2)))
    y = max(0, min(height - crop_height, round((top + bottom - crop_height) / 2)))
    if x > left or y > top or x + crop_width < right or y + crop_height < bottom:
        return image
    margin_x = 0.20 * (right - left)
    margin_y = 0.10 * (bottom - top)
    if (
        x > 0 and left - x < margin_x
        or x + crop_width < width and x + crop_width - right < margin_x
        or y > 0 and top - y < margin_y
        or y + crop_height < height and y + crop_height - bottom < margin_y
    ):
        return image
    if (crop_width, crop_height) == image.size:
        return image
    return image.crop((x, y, x + crop_width, y + crop_height))
