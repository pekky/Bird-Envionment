# YAMNet 模型

服务用 YAMNet 检测人声、车声、风声和鸟鸣的时段。模型取自 Google AI Edge 的 MediaPipe Audio Classifier 模型发布页，使用 Apache License 2.0。[固定版本及模型文件](https://huggingface.co/litert-community/MediaPipe-AudioClassifier-YAMNet/tree/fcd63e19bd0a7a0d3d8c9c070af1898f7dd29675) · [Apache License 2.0](LICENSE-yamnet.txt)

`yamnet.tflite` 的 SHA-256 为 `4d8b4a53282dc83ef04e3e7dbc4fbc98082e34e44ed798e16c3a0cdd4c584faf`。

# 鸟照定位模型

看板使用 TensorFlow 官方发布的 COCO SSD MobileNet V1 模型定位照片里的鸟。模型为发布归档中的 `detect.tflite`，使用 [Apache License 2.0](LICENSE-yamnet.txt)。[TensorFlow 模型说明](https://github.com/tensorflow/models/blob/master/research/object_detection/g3doc/running_on_mobile_tensorflowlite.md) · [原始归档](https://storage.googleapis.com/download.tensorflow.org/models/tflite/coco_ssd_mobilenet_v1_1.0_quant_2018_06_29.zip)

`ssd_mobilenet_v1.tflite` 的 SHA-256 为 `e4b118e5e4531945de2e659742c7c590f7536f8d0ed26d135abcfe83b4779d13`。
