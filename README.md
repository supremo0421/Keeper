# Keeper

**공연 사진 수천 장에서 먼저 검토할 컷을 골라 주는 Windows 앱입니다.**

연사 사진은 무대 전체로 보면 비슷해도 확대해 보면 눈을 감은 순간이나 초점이 다릅니다. Keeper는 같은 장면을 묶고 대표 컷을 추천합니다. 사진을 누르면 얼굴별 초점과 눈 상태를 확인할 수 있고, 마지막 선택은 촬영자가 합니다.

![Keeper에서 얼굴별 초점과 눈 상태, 사진의 평가 근거를 검토하는 화면](docs/images/review.png)

[설치 및 실행](#설치-및-실행) · [선택 모델](#선택-모델) · [분석 기록](#분석-기록) · [코드 구성](#코드-구성)

## 사진을 고르는 과정

1. **폴더 분석**에서 촬영 폴더를 고릅니다. RAW, HIF, JPEG 등 여러 형식을 함께 읽고 이미 분석한 사진은 로컬 캐시를 재사용합니다.
2. **추천 후보**에서 유사 사진 묶음마다 대표 컷 한 장을 먼저 봅니다. 선명도, 얼굴 가시성, 조명 등 항목별 점수와 추천 이유를 확인합니다.
3. **유사 사진 비교**에서 최대 세 장을 나란히 놓고 원본 크기로 확대합니다. `P`로 선정, `U`로 보류, `X`로 제외합니다. 제외해도 원본 파일은 지워지지 않습니다.
4. **선정 사진 내보내기**를 누르면 새 폴더에 원본 파일을 복사하고 SHA-256으로 복사본이 원본과 일치하는지 확인합니다.

<details>
<summary>같은 장면에서 세 컷을 비교하는 화면 보기</summary>

![연사 세 장의 얼굴별 검출 결과와 점수를 비교하는 화면](docs/images/compare.png)

</details>

### 기본 점수와 개인 취향

기본 점수는 평가할 수 있는 항목만 가중 평균합니다. 얼굴이 잡히지 않은 사진에서 눈이나 표정을 0점으로 처리하지 않습니다. 여러 얼굴이 있으면 크기와 검출 신뢰도로 주 얼굴을 정해 채점하고, 상세 화면에서 다른 얼굴도 확인할 수 있습니다.

선정 여부와 별개로 서로 다른 사진에 **선호**와 **비선호**를 각각 두 장 이상 표시한 뒤 **취향 재학습**을 누르면 개인별 순위가 적용됩니다. 중복 파일과 서로 모순되는 평가를 걸러 낸 뒤 정규화된 선형 모델로 취향을 추정합니다. 종합 점수에는 기본 점수 75%와 취향 점수 25%를 반영합니다.

## 설치 및 실행

Windows 64비트, Python 3.11 이상, Git을 준비합니다. 아래 명령은 PowerShell 기준입니다.

```powershell
git clone https://github.com/supremo0421/Keeper.git
cd Keeper
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe fetch_models.py
.\run.cmd
```

기본 설치는 OpenCV YuNet 모델을 받습니다. 다운로드한 파일은 SHA-256으로 검증합니다. 실행 후 브라우저에서 [로컬 갤러리](http://127.0.0.1:8765/)가 열립니다. 창을 닫아도 서버는 실행 중이므로 작업을 마칠 때는 **Keeper 종료**를 누르세요.

- 사진 분석과 취향 학습은 PC에서 실행합니다. 설치와 모델 다운로드에는 인터넷 연결이 필요합니다.
- 기본 저장 위치는 `work/`입니다. SQLite 카탈로그, 원본 경로, 미리보기, 취향 평가와 내보낸 사진을 이곳에 보관합니다. 모델은 `models/`에 저장합니다. 두 폴더 모두 Git 추적에서 제외합니다.
- 설치된 환경에서 `.\.venv\Scripts\python.exe app.py --help`로 데이터 폴더, 포트, 모델 경로, 연산 장치 옵션을 확인할 수 있습니다.
- Windows 앱 창으로 열려면 .NET Framework C# 컴파일러가 설치된 환경에서 `.\windows\build.ps1`을 실행하세요. 생성된 `Keeper.exe`는 같은 폴더의 Python 소스와 가상환경을 사용하는 실행기입니다.

## 선택 모델

기본 모드에서는 눈 주변의 초점을 측정합니다. 아래 두 기능은 따로 추가할 수 있습니다. 화면 캡처는 두 기능을 모두 켠 상태입니다.

**눈 감김과 표정**을 확인하려면 MediaPipe Face Landmarker를 준비합니다.

```powershell
.\.venv\Scripts\python.exe -m pip install mediapipe==0.10.35
.\.venv\Scripts\python.exe fetch_models.py --landmarks
```

**미적 점수와 이미지 임베딩**까지 사용하려면 다음 명령을 실행합니다. SigLIP 가중치만 약 3.5GB이며 PyTorch와 기타 패키지에 추가 공간이 필요합니다. 이 구성에는 위의 눈 감김 분석 기능도 포함됩니다.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-ai.txt
.\.venv\Scripts\python.exe fetch_models.py --landmarks --aesthetics
```

설치 후 Keeper를 다시 실행합니다. SigLIP 옵션을 끄면 구도, 조명, 색감, 선명도를 조합해 미적 점수를 계산합니다. CUDA 지원 PyTorch와 호환 GPU가 있으면 GPU를 사용하고, 그 외에는 CPU를 사용합니다. [외부 모델 및 참고 프로젝트](docs/third-party.md)

## 분석 기록

2026년 11월 29일에 한 공연의 사진 폴더를 분석한 기록입니다. RTX 3060 Laptop GPU 6GB에서 SigLIP와 Aesthetic Predictor V2.5를 켜고 두 장씩 처리했습니다.

| 항목 | 측정 결과 |
| --- | --- |
| 입력 | 3,053장 · ARW 2,651장, HIF 269장, JPEG 133장 |
| 분석 시간 | 24분 59.71초 |
| 읽기 오류 | 0건 |
| 우선 검토 후보 | 793장 · 유사 그룹 538개에서 한 장씩, 단독 사진 255장 |
| 원본 확인 | 전체 경로·크기·수정 시각 일치, 형식별 표본 5장씩 SHA-256 일치 |

793장은 먼저 검토할 후보 수입니다. 실제로 몇 장을 보관할지는 사용자가 결정합니다. 처리 시간은 장비와 사진 형식에 따라 달라지며, 무대 조명이 강하거나 얼굴이 작거나 가려진 경우에는 직접 확대해서 확인하는 편이 좋습니다.

## 코드 구성

| 파일 | 역할 |
| --- | --- |
| [app.py](app.py) · [desktop.py](desktop.py) | Flask 로컬 서버, 검토 API, Windows 폴더 선택 |
| [imaging.py](imaging.py) | RAW·HEIF 디코딩, 얼굴과 초점 분석, 미리보기 생성 |
| [aesthetics.py](aesthetics.py) | 선택형 SigLIP 추론, GPU 메모리 부족 시 배치 크기 조절 |
| [ranking.py](ranking.py) | 유사 사진 묶기, 취향 학습, 후보 순위 결정 |
| [catalog.py](catalog.py) | SQLite 캐시, 작업 취소와 복구, 내보내기 검증 |
| [gallery.js](static/gallery.js) · [face-hud.js](static/face-hud.js) | 사진 탐색, 비교, 얼굴별 분석 결과 표시 |

### 테스트

기본 설치와 YuNet 다운로드 후 프로젝트 루트에서 실행합니다.

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

테스트는 임시 폴더에 사진과 별도 카탈로그를 생성합니다. 재분석 실패와 취소 시의 복구, 검토 결과 유지, 원본 해상도, 내보낸 파일의 무결성, 종료 동작과 로컬 요청 검증을 확인합니다.
