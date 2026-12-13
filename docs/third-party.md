# 참고한 프로젝트와 외부 모델

| 프로젝트 또는 모델 | 확인 결과와 적용 |
| --- | --- |
| [Facet](https://github.com/ncoevoet/facet) | [MIT](https://github.com/ncoevoet/facet/blob/master/LICENSE). 기술·얼굴·구도 분석기, SQLite 캐시, 갤러리와 연사 비교 라우터를 검토했습니다. 평가와 갤러리 계층을 나누는 구조를 적용했습니다. |
| [photo-manager](https://github.com/itsaldrincr/photo-manager) | [MIT](https://github.com/itsaldrincr/photo-manager/blob/main/LICENSE). 저비용 지표, 촬영 시각이 가까운 중복 후보, 신경망 평가의 단계별 구성을 검토했습니다. Windows에 맞춰 OpenCV와 선택형 SigLIP 경로를 구현했습니다. |
| [photo-sorter](https://github.com/rickkeller/photo-sorter) | [MIT](https://github.com/rickkeller/photo-sorter/blob/master/LICENSE). 임베딩과 그룹 추천, 중단 후 캐시 재사용, 원본 복사 방식에 참고했습니다. |
| [Aesthetic Predictor V2.5](https://github.com/discus0434/aesthetic-predictor-v2-5) | [AGPL-3.0](https://github.com/discus0434/aesthetic-predictor-v2-5/blob/main/LICENSE). 공식 Python 패키지의 예측 클래스와 [가중치](https://github.com/discus0434/aesthetic-predictor-v2-5/blob/c0e15567fa61252cbff43d70c49a8bd27202ca9a/models/aesthetic_predictor_v2_5.pth)를 사용합니다. 검토한 저장소에서 헤드 가중치에 별도 라이선스 표기를 찾지 못했습니다. 재배포나 외부 서비스 운영을 계획하면 AGPL 조건과 가중치 권리를 확인해야 합니다. |
| [Google SigLIP SO400M](https://huggingface.co/google/siglip-so400m-patch14-384) | 모델 카드에 Apache-2.0 표기. Hugging Face 리비전 9fdffc58afc957d1a03a25b10dba0329ab15c2a3의 로컬 safetensors 가중치를 사용합니다. |
| [YuNet 2023mar](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) | [모델 폴더의 MIT](https://github.com/opencv/opencv_zoo/blob/main/models/face_detection_yunet/LICENSE). 설치 단계에서 ONNX 모델을 내려받습니다. |
| [MediaPipe Face Landmarker](https://developers.google.com/edge/mediapipe/solutions/vision/face_landmarker#models) | [MediaPipe 코드 Apache-2.0](https://github.com/google-ai-edge/mediapipe/blob/master/LICENSE). Google 공식 모델 번들을 로컬로 받습니다. 재배포 시 모델 카드와 번들에 포함된 부속 파일 조건을 확인해야 합니다. |

Facet, photo-manager, photo-sorter의 코드나 가중치는 포함하지 않습니다. 모델과 외부 패키지의 이용 조건은 각 배포처를 참고하세요.
