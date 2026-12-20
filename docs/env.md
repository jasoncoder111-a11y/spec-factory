# 맥북 개발 환경 (T-01)

| 항목 | 내용 |
| --- | --- |
| 역할 | 공장을 만드는 맥북의 도구 버전, 로컬 모델 구동 방법과 측정값 |
| 관련 | 실행계획 T-01, 기획서 §6, PRD §9 |
| 측정일 | 2026-12-18 |

## 1. 하드웨어

| 항목 | 값 |
| --- | --- |
| 기기 | MacBook Pro, Apple M2 |
| 통합 메모리 | 24GB (Metal 권장 작업 메모리 `recommendedMaxWorkingSetSize` 19,070MB) |
| macOS | 26.5.1 (25F80) |
| 디스크 | 460GB, 모델 두 개를 받은 뒤 여유 약 10GB |

## 2. 도구 버전

| 도구 | 버전 | 설치 경로·방법 |
| --- | --- | --- |
| Python | 3.15.3 | Homebrew `python@3.15` (`python3.15`) |
| gh CLI | 2.83.2 (2025-12-10) | Homebrew |
| OpenCode | 1.1.8 | `~/.opencode/bin/opencode` |
| llama.cpp | b8680 (15f786e65), AppleClang 21 빌드 | Homebrew `llama-server`. 리뷰 모델에 씀 |
| llama.cpp (주 모델용) | b13512 | GitHub 공식 릴리스를 시범 폴더에 따로 풀어 씀. 릴리스 digest와 일치 확인 (2026-12-19, T-21) |
| Ollama | 0.40.17 | 설치되어 있으나 이 작업에서는 쓰지 않음 |
| uv | 0.13.12 | Homebrew |
| git | 2.50.1 (Apple Git-155) | macOS 기본 |
| Opengrep | 2.2.0 (LGPL-2.1) | GitHub 공식 릴리스 `opengrep_osx_arm64`를 `~/.local/bin/opengrep`에 둠. SHA-256 `d7883ca8…5f26618`(릴리스 digest와 일치), sigstore 서명 인증서 확인 (2026-12-18, T-19) |
| Prism CLI | 5.16.0 (Apache-2.0) | `npm install -g --ignore-scripts @stoplight/prism-cli@5.16.0` → `~/.local/bin/prism`. `sf run`이 `fe` 이슈에서 `127.0.0.1:4010`으로 띄움 (2026-12-19, T-25) |

모델 구동은 llama.cpp `llama-server`로 한다. OpenAI 호환 API(`/v1/chat/completions`)를 localhost에 연다.

## 3. 모델 파일

`~/models/`에 둔다.

| 역할 | 파일 | 출처 | 크기 |
| --- | --- | --- | --- |
| 주 모델 (T-21부터) | `Qwen3.5-9B-Q4_K_M.gguf` | `unsloth/Qwen3.5-9B-GGUF` (SHA-256 확인) | 5,680,522,464 바이트 (5.7GB) |
| 이전 주 모델 (T-21에서 교체, 파일 삭제) | `Qwen3.6-35B-A3B-UD-IQ3_S.gguf` | `unsloth/Qwen3.6-35B-A3B-GGUF` | 13,676,723,168 바이트 (13.7GB) |
| 리뷰 모델 | `gpt-oss-20b-MXFP4.gguf` | `ggml-org/gpt-oss-20b-GGUF` | 12,109,566,624 바이트 (12.1GB) |

받은 파일 크기는 Hugging Face의 `x-linked-size`와 일치함을 확인했다.

## 4. 구동 명령

```bash
# 주 모델 (포트 8081). sf run 은 문맥 128K (T-21. 64K 로도 이슈 하나의 대화가 넘친다). llama.cpp b13512 로 띄움
llama-server -m ~/models/Qwen3.5-9B-Q4_K_M.gguf -ngl 99 -c 131072 --host 127.0.0.1 --port 8081 --jinja \
  --timeout 1800 --chat-template-kwargs '{"enable_thinking":false}'

# 리뷰 모델 (포트 8082). 문서 평가(sf review)는 큰 문서(스웨거 약 40KB)를 통째로 넣으므로 문맥 32K
llama-server -m ~/models/gpt-oss-20b-MXFP4.gguf -ngl 99 -c 32768 --host 127.0.0.1 --port 8082 --jinja
```

응답 확인:

```bash
curl -s http://127.0.0.1:8081/v1/chat/completions -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"Say OK."}],"max_tokens":64}'
```

`-ngl 99`는 모든 층을 GPU(Metal)에 올린다. `sf run`은 주 모델을 문맥 131,072로 돌린다. T-21의 모델 비교에서 이슈 하나(T-03)를 돌린 실측: 대화 최대 86,685토큰, 문맥 초과 없음, 시스템 wired 최대 13,777MB, 서버 rss 최대 11,890MB, 스왑 최대 5,879MB, 프롬프트 처리 103.6 tok/s, 생성 8.22 tok/s(2026-12-20).

이전 주 모델(Qwen3.6-35B-A3B)은 문맥 65,536에서 KV 캐시 1,280MiB, 최대 메모리 약 16.7GB였고 일부 시도가 문맥을 넘었다(`Context size has been exceeded`, 2026-12-19, T-21). 마감 관문의 검토(`sf gate backend`)는 리뷰 모델에 17,481토큰을 한 번에 넣으면 약 7분 동안 출력 상한 8,192토큰을 다 쓰고 답을 내지 못했다. 15,000자씩 나눠 물은 뒤에는 여섯 묶음(질문마다 1,725~4,149토큰, 출력 827~5,903토큰) 모두 답이 끝났고, 관문 전체에 817초가 걸렸다. 다른 프로그램과 함께 돌린 다음 실행은 1,627초였고, 여섯 묶음 가운데 하나가 출력 상한을 다 써 빈 답이었다(2026-12-20, T-21). §5~§7의 주 모델 수치는 이전 주 모델을 문맥 16,384로 잰 값이다. `sf review`의 기본 평가 모델 주소는 `http://127.0.0.1:8082`(프로젝트 `sf.toml`의 `[models]`)다.

## 5. 측정값 (모델 하나씩 단독 구동)

같은 질문(한국어 코드 작성 요청)을 두 번 보내고 두 번째 응답의 수치를 적었다. 생성 토큰은 800개 상한까지 냈다.

| 항목 | 이전 주 모델 Qwen3.6-35B-A3B UD-IQ3_S | 리뷰 모델 gpt-oss-20b MXFP4 |
| --- | --- | --- |
| localhost 응답 | 확인 (포트 8081) | 확인 (포트 8082) |
| 적재 시간 (파일 캐시 있음) | 4초 | 17초 |
| 생성 속도 | 19.4 tok/s | 28.0 tok/s |
| 프롬프트 처리 속도 | 82.6 tok/s | 159.8 tok/s |
| GPU 모델 버퍼 | 13,033MiB | 11,536MiB |
| GPU KV 캐시 (16K) | 320MiB | 408MiB |
| GPU 계산 버퍼 | 489MiB | 398MiB |
| 프로세스 최대 footprint | 792MB | 600MB |
| 시스템 wired 메모리 최대 | 16,779MB (구동 전 2,491MB) | 15,011MB (구동 전 2,417MB) |
| **최대 메모리 (wired 증가분 + 프로세스)** | **약 15.1GB** | **약 13.2GB** |

- 시스템 wired 메모리는 0.5초마다 `vm_stat`으로 재서 최댓값을 적었다. GPU 버퍼는 llama.cpp 시작 로그 값이다.
- Qwen3.6은 기본으로 생각(thinking) 과정을 `reasoning_content`에 먼저 쓴다. 출력 상한이 작으면 `content`가 비어 돌아올 수 있으니 상한을 넉넉히 준다.
- Qwen3.5-9B는 생각 모드를 끄고 띄운다(T-22). 켜 두면 도구 호출을 생각 과정 안에 써서 호출이 실행되지 않고, OpenCode가 정상 종료로 끝난다(시범 T-09 시도 2~4).

## 6. 동시 적재 시험: 불가

두 모델을 동시에 올린 시험(2026-12-18) 결과다.

- 두 서버 모두 적재와 짧은 응답("Say OK.")까지는 됐다. GPU 버퍼 합계 약 26GB가 24GB 메모리를 넘어 스왑이 8GB 중 7.9GB까지 찼다.
- 실제 길이의 요청을 보내자 두 서버 모두 HTTP 500으로 실패했다. 로그: `Insufficient Memory (kIOGPUCommandBufferCallbackErrorOutOfMemory)`, `Compute error`. 이후 Metal 백엔드가 오류 상태로 남아 서버를 다시 띄워야 했다.

따라서 이 맥북에서는 **두 모델을 교대로 실행한다.**

## 7. 교대 실행 절차

한 번에 모델 하나만 띄운다. 생성 단계는 주 모델, 리뷰 단계는 리뷰 모델로 바꾼다.

1. 떠 있는 서버를 멈춘다: `pkill -INT -x llama-server`
2. 프로세스가 사라졌는지 확인한다: `pgrep -x llama-server` 가 아무것도 출력하지 않아야 한다.
3. 필요한 모델을 §4 명령으로 띄운다. 로그에 `server is listening`이 나오면 준비된 것이다.
4. `curl http://127.0.0.1:<포트>/health` 가 `{"status":"ok"}`인지 확인하고 요청을 보낸다.

모델 전환 비용은 파일이 디스크 캐시에 있을 때 주 모델 약 4초, 리뷰 모델 약 17초다. 포트를 모델마다 고정(주 8081, 리뷰 8082)해 두면 어느 모델이 떠 있는지 포트로 구분할 수 있다.

## 8. 작업 중 주의

- 맥북이 잠자기에 들어가면 다운로드와 원격 작업이 끊긴다(2026-12-18 13:25~13:38 잠자기로 다운로드가 끊김). 긴 작업 중에는 `caffeinate -dims` 를 켜 둔다.
- 모델 구동 중에는 다른 큰 앱을 줄인다. 단독 구동만으로도 wired 메모리가 15~17GB에 이른다.
