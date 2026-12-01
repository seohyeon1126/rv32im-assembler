# AI 사용 내역

과제 안내에 따라 AI 를 사용했음을 밝히고, 사용한 프롬프트와 AI 가 한 일을 기록한다.

- 사용한 AI: Claude (Anthropic), claude.ai 에서 사용
- 범위: 어셈블러 코드, 테스트, 검증 스크립트, 문서 초안 작성과 검증 실행
- 과제 규칙상 "AI 를 쓰는 경우엔 예제의 내용이 모두 돌아야 함" → 수식 등 PDF 에서 "구현하지 않아도 됨" 으로 둔 부분까지 구현했고, 예제 4개를 CPUlator 에서 모두 실행해 확인했다 ([VERIFICATION.md](VERIFICATION.md) ⑤).

## 1. 초기 생성 프롬프트

첨부 파일: 과제 PDF (`RV32IM 어셈블러` 과제 설명 25쪽), 예제 소스 4개 (`asm_example1.s` ~ `asm_example4.s`)

```
과제 수행하게 도와줘
```

![초기 생성 프롬프트 (2026-11-18, 첨부 5개와 함께)](img/prompt_initial.png)

AI 는 이 한 줄과 첨부 파일만으로 다음을 판단하고 진행했다.

1. PDF 를 읽고 요구사항 정리: 2-pass, CPU 명령 56개, 가상 명령, 지시어, `.bin`/`.lst` 출력, 오류 처리, 제출물(README·검증 문서·AI 프롬프트)
2. 예제 4개를 읽고 PDF 표에 없지만 필요한 것 찾기: 수식, `csrs`, `bltz`/`bgtz`, 문자 상수 이스케이프(`'\r'`), 문자열의 `\b`, 한 줄의 라벨+명령, `.space LINE_MAX`(상수 이름) 등
3. 언어 선택: Python (PDF 가 `open(f, 'wb')` 로 Python 을 예로 들었음, 표준 라이브러리만 사용)
4. 검증 방법 설계: 독립적인 정답지로 LLVM 어셈블러/링커를 쓰는 바이트 비교 (작업 환경에 LLVM 18 이 있었음)

## 2. 검증 단계 (AI 가 수행한 순서)

| 순서 | 내용 | 결과 |
|---|---|---|
| 1 | `rvasm.py` 작성 후 예제 4개 어셈블 | 모두 성공 |
| 2 | `tools/llvm_crosscheck.py` 작성, 예제 4개를 LLVM 결과와 바이트 비교 | 처음부터 모두 일치 |
| 3 | 비교가 진짜 오류를 잡는지 확인: B-type 인코딩에 일부러 버그를 넣고 재실행 | 버그를 정확히 잡음 → 복원 후 다시 일치 |
| 4 | 모든 명령을 쓰는 `tests/all_instructions.s`, PDF 예제 2개, 오류 소스 30개, 자동 테스트 `tests/run_tests.py` 작성 | 15개 테스트 중 2개 실패 → 테스트 쪽 실수(라벨 이름 `t2`, data 시작 주소 가정)로 확인, 수정 후 모두 통과 |
| 5 | CPUlator 에 ELF / raw `.bin` 을 올려 예제 1~4 실행 (데스크톱 앱의 브라우저에서) | 모두 동작 |

캡처 (자세한 내용은 [VERIFICATION.md](VERIFICATION.md) ①, ⑥):

![LLVM 과 바이트 비교 결과: 7개 모두 일치](img/verify_llvm_ok.png)

![일부러 넣은 B-type 버그를 비교가 잡아낸 결과](img/verify_bug_diff.png)

검증 중 발견한 문제와 수정은 [VERIFICATION.md 의 마지막 표](VERIFICATION.md#진행-중-발견한-문제와-수정) 에 정리했다.

## 3. 판단이 필요했던 부분 (AI 가 정하고 문서에 남긴 것)

| 내용 | 결정 | 이유 |
|---|---|---|
| PDF 의 `jal label → jal a0, label` | `jal ra, label` | PDF 오타로 판단. 표준이 `ra` 이고, 예제가 `jal SUB` → `ret` 으로 동작 |
| 수식 우선순위 | GNU as 와 같게 | CPUlator 가 GNU as 를 쓰므로 같은 소스가 같은 값을 내도록 |
| 숫자만 있는 분기 대상 (`beq a0, a1, 8`) | 오프셋으로 해석 | PDF 의 "`beq a0, a1, +8` → 0x00B50463" 예와 같게 (LLVM 도 같음) |
| `.text` 안의 `.align` 채움 | 0 | PDF "채워지는 부분은 0" |
| CPUlator 로드 | raw `.bin` (Load/Save Memory) 과 ELF 둘 다 | ELF 는 PC 와 라벨이 자동으로 잡혀 시연이 편함 |

## 4. 이후 추가 프롬프트

(이 아래에 직접 수정·질문할 때 쓴 프롬프트를 이어서 적는다.)

### 2026-12-01 — 제출 준비와 이해·검증 질문 (Claude, claude.ai)

제출 준비 과정에서 GitHub 저장소 만들기, 동영상 촬영 순서(예제 4: ELF 로드, 예제 1: raw `.bin` 로드), CPUlator 로드 중 막힌 부분(파일을 올리기 전에 실행해 빈 메모리 `aaaaaaaa` 를 실행한 문제)을 물어 해결했다. 그 뒤 코드를 직접 이해하고 검증하려고 아래 세 질문을 했다.

**① 구조 이해**

```
rvasm.py의 Pass 1과 Pass 2가 각각 무슨 일을 하는지 설명해줘. li가 왜 4바이트 또는 8바이트가 되는지도.
```

- 실제 흐름은 Pass 0(줄 분석, `.equ` 수집) → Pass 1(문장 크기와 라벨 주소 확정) → 배치(text 0x00010000, data·bss 16바이트 정렬) → Pass 2(인코딩, 오류 검사).
- Pass 2 가 만든 크기가 Pass 1 에서 센 크기와 다르면 "내부 오류: 크기 불일치" 를 내서 두 Pass 의 크기를 항상 맞춘다.
- `li` 는 Pass 1 시점에 값을 알고, 주소가 아니고, −2048~2047 이면 `addi` 1개(4바이트), 아니면 `lui`+`addi`(8바이트). 라벨이 들어간 `li` 는 Pass 1 에 주소를 몰라 항상 8바이트.
- `build/ex1_stopwatch.lst` 로 확인: `li t1, 0x7` → `00700313` (4바이트), `li t1, TIMER_PERIOD`(500000) → `0007A337` + `12030313` (8바이트), `li sp, STACK_TOP` → `lo == 0` 이어도 `addi sp, sp, 0` 을 남김.

**② 인코딩 손 계산**

```
beq 명령 하나를 골라서 오프셋이 비트로 어떻게 배치되는지 손으로 계산해 보여주고, build 폴더의 .lst 출력과 맞는지 확인해줘
```

| 명령 (`.lst`) | offset | imm[12] / imm[10:5] / imm[4:1] / imm[11] | 손 계산 | `.lst` |
|---|---|---|---|---|
| ex1 `0x10098` `beq t0, t1, DO_TIMER` | +20 | 0 / 000000 / 1010 / 0 | `0x00628A63` | `00628A63` 일치 |
| ex2 `0x10060` `beqz a0, WAIT_START` | −4 | 1 / 111111 / 1110 / 1 | `0xFE050EE3` | `FE050EE3` 일치 |

imm[11] 이 비트 7 에 들어가는 것이 B-type 의 함정이고, 11월 18일 버그 주입 테스트가 바로 이 자리를 바꿔 −4 를 −2050 으로 만들었다 (위 캡처).

**③ PDF 와 다르게 정한 부분 확인**

```
PDF에서 'jal label → jal a0, label'이 오타라는 판단이 맞는지 RISC-V 문서 기준으로 확인해줘
```

- RISC-V ABI 레지스터 규약: `x1`/`ra` = Return address, `x10`~`x17`/`a0`~`a7` = Argument registers.
- RISC-V ISA 명세(CFI 절): `rd` 가 `x1` 또는 `x5` 인 `JAL`/`JALR` 을 함수 호출로 본다.
- LLVM `llvm-mc` 로 확인: `jal foo` 와 `jal ra, foo` 의 인코딩이 같고, `jal a0, foo` 는 다르다.
- 예제 4개에 피연산자 하나짜리 `jal LABEL` 이 81번 나온다. `a0` 로 확장하면 예제 1 `UPDATE_DISPLAY` 에서 `TWO_DIGITS` 에 넘기는 인자(`a0`)가 복귀 주소로 덮이고, `ret`(`jalr x0, 0(ra)`) 으로 돌아오지도 못한다.
- 결론: 오타로 보고 `jal ra, label` 로 구현한 판단이 맞다.
