# 검증 과정과 결과

## 요약

| 검증 | 방법 | 결과 |
|---|---|---|
| ① 교차 검증 (바이트 비교) | 같은 소스를 LLVM 18 (`llvm-mc` + `ld.lld`)로 같은 메모리 배치에 링크한 이미지와 바이트 단위 비교 | 예제 4개 + 테스트 소스 3개 **모두 일치** |
| ② 알려진 값 | 과제 PDF 에 적힌 기계어 (인코딩 예, `li`/`la` 예, 리스팅 예) 와 비교 | **일치** |
| ③ 명령 망라 | CPU 명령 56개 + 가상 명령 32종 + 지시어 전부를 쓰는 `tests/all_instructions.s` 를 ①로 비교 | **673 바이트 일치** |
| ④ 오류 검출 | 일부러 틀린 소스 30개가 정해진 오류를 내는지, `.bin` 을 만들지 않는지 | **30/30 통과** |
| ⑤ 실제 실행 | CPUlator (rv32-de10-lite) 에 올려 실행 | 예제 1·2·3·4 **모두 동작** |
| ⑥ 검증 자체의 검증 | 어셈블러에 일부러 버그를 넣고 ①이 잡아내는지 | **잡아냄** |

자동 테스트 실행: `python3 tests/run_tests.py` → `Ran 15 tests … OK`

---

## ① LLVM 교차 검증 (`tools/llvm_crosscheck.py`)

어셈블러가 맞는지 판단하려면 "정답" 이 필요하다. 손으로 인코딩한 값은 내가 틀리면 같이 틀리므로, 독립적으로 만들어진 산업용 어셈블러인 LLVM 을 정답지로 썼다.

### 절차
1. `rvasm` 으로 `prog.s` → `prog.bin`
2. 같은 소스를 LLVM 용으로 **두 군데만** 고친 `ref.s` 를 만든다. 과제 규칙과 LLVM 의 기본 확장이 다른 부분이다.
   - 2명령으로 정해진 `li` → `lui rd, %hi(expr)` + `addi rd, rd, %lo(expr)`
     (LLVM 은 하위 12비트가 0 이면 `addi` 를 생략해 1명령으로 만들지만, 과제는 "lo == 0 이어도 생략하지 않음")
   - `call`/`tail` → `jal ra/x0, L` (LLVM 은 `auipc`+`jalr` 8바이트로 확장, 과제는 `jal` 1명령)

   나머지 — 모든 명령 인코딩, 수식 계산, `la` 의 PC 상대 계산, 분기 오프셋, 데이터 지시어 — 는 손대지 않고 LLVM 이 직접 계산한다.
3. `llvm-mc -triple=riscv32 -mattr=+m,+zicsr,-relax,-c -filetype=obj` 로 오브젝트 생성
4. 아래 링커 스크립트로 `ld.lld` 링크 → `llvm-objcopy -O binary`
   ```
   . = 0x00010000;  .text : { *(.text) }
   . = ALIGN(16);   _data_start = .;  .data : { *(.data) }
   . = ALIGN(16);   _bss_start = .;   .bss  : { *(.bss) }   _bss_end = .;
   _stack_top = 0x00040000;  TEXT_START = 0x00010000;
   ```
5. 두 이미지를 바이트 비교. 다르면 주소와 양쪽 디스어셈블을 출력.

### 결과
```
$ python3 tools/llvm_crosscheck.py examples/*.s tests/*.s
[ OK ] examples/ex1_stopwatch.s: 716 바이트 일치 (text 680 B ≈ 170 워드, data 28 B)
[ OK ] examples/ex2_reaction.s: 796 바이트 일치 (text 664 B ≈ 166 워드, data 124 B)
[ OK ] examples/ex3_bounce.s: 884 바이트 일치 (text 800 B ≈ 200 워드, data 84 B)
[ OK ] examples/ex4_shell.s: 2380 바이트 일치 (text 1916 B ≈ 479 워드, data 460 B)
[ OK ] tests/all_instructions.s: 673 바이트 일치 (text 580 B ≈ 145 워드, data 81 B)
[ OK ] tests/pdf_listing.s: 52 바이트 일치 (text 44 B ≈ 11 워드, data 4 B)
[ OK ] tests/pdf_switch_led.s: 68 바이트 일치 (text 64 B ≈ 16 워드, data 4 B)
```

---

## ② 과제 PDF 의 값과 비교 (`tests/run_tests.py`)

| 항목 | 기대 (PDF) | rvasm |
|---|---|---|
| `sw t0, 8(sp)` | `0x00512423` | 일치 |
| `beq a0, a1, +8` | `0x00B50463` | 일치 |
| `nop` / `ecall` / `ebreak` / `fence` / `mret` / `wfi` | 고정 값 | 일치 |
| `li t0, 0x12345FFF` | `lui t0, 0x12346` + `addi t0, t0, -1` | 일치 |
| `la` (PC=0x10008, sym=0x10400) | `auipc t0, 0` + `addi t0, t0, 0x3F8` | 일치 |
| PDF '출력 형식' 리스팅 (13워드: 명령 11 + 패딩 + `count`) | `00040137 00010113 FF2002B7 … FF1FF06F 00000000 00000000` | 일치 (심볼 `_start 00010000 T G`, `count 00010030 D` 까지) |

`tests/pdf_listing.s` 를 어셈블한 `build/pdf_listing.lst` 를 PDF 의 리스팅과 나란히 놓으면 줄마다 같다.

---

## ③ 명령 망라 테스트

`tests/all_instructions.s` 는 구현 대상을 빠짐없이 한 번 이상 쓴다. 테스트가 소스를 분석해 **"안 쓴 CPU 명령 / 가상 명령 / 지시어" 가 0개**인지 확인한 뒤 ①로 LLVM 과 비교한다. 경계값도 넣었다.

- 즉시값 경계: `addi …, 2047`, `addi …, -2048`, `sw t0, 2047(sp)`, `sw t0, -2048(sp)`, `slli …, 31`
- `li` 경계: `-2048`(1명령) / `2048`(2명령) / `0x7FFFFFFF` / `0x80000000` / `0xFFFFFFFF`(= −1, 1명령) / `lo == 0`
- 분기 앞·뒤 방향, `jal` 1·2 피연산자, `jalr` 4가지 형식, 숫자 CSR(`0x7C0`)
- 수식: `(1 << 16) | (1 << 18)`, `120 * 512 / 4`, `-'a' + 10`, 문자 상수 `' '`, `'\n'`
- 데이터: `.word label`(점프 테이블), `.byte -128, 255, 'z'`, `.half -32768, 65535`, 이스케이프 문자열, `.align`, `.space`, `.bss`, 두 번째 `.text`

---

## ④ 오류 검출 테스트 (`tests/errors/`)

파일마다 첫 줄에 `# expect: <나와야 할 오류 문구>` 를 적어 두고, 테스트가 그 문구가 오류 메시지에 있는지 확인한다.

| 분류 | 파일 |
|---|---|
| 라벨 | `undefined_label`, `duplicate_label`, `predefined_redef` |
| 즉시값 범위 | `imm_range_addi` (5000), `imm_range_lw` (4096), `imm_range_sw`, `shamt_range` (32), `csr_uimm_range`, `csr_number_range`, `li_range`, `lui_range`, `byte_range`, `half_range` |
| 분기/점프 | `branch_too_far` (±4 KiB 밖), `branch_odd` (홀수), `jal_too_far` (±1 MiB 밖) |
| 피연산자 | `operand_count`, `bad_register` (`x32`), `bad_register2` (`t7`), `register_as_imm`, `bad_memory_operand` |
| 명령/지시어 | `unknown_instr` (`fadd.s`), `unknown_directive` (`.section`), `bss_data`, `bss_instr` |
| `.equ`/수식 | `equ_redefine`, `equ_cycle`, `bad_expression`, `div_by_zero` |
| 여러 개 | `multiple_errors` — 오류 4개를 **한 번에 모두** 보고하는지 (`# expect-count: 4`) |

그리고 CLI 로 실행했을 때 종료 코드가 1 이고, **예전에 만들어 둔 `.bin` 이 있어도 지워서 남기지 않는지** 확인한다.

---

## ⑤ CPUlator 실제 실행

`https://cpulator.01xz.net/?sys=rv32-de10-lite` 에서 두 가지 로드 방법을 모두 확인했다.

| 예제 | 로드 방법 | 확인한 동작 |
|---|---|---|
| 4. 명령 해석기 | `--elf` → File › Load ELF | 배너 출력, `HELP`, `LED 0x155`(LEDR 패턴), `HEX 1234`, `hex abcdef`(HEX5-0 에 `AbCdEF`, 소문자 입력), `SW`, `TIMER 500`(LEDR9 가 500 ms 마다 토글, 타이머 IRQ 16), 모르는 명령·7자리 HEX 에 대한 안내 메시지 |
| 1. 스톱워치 | **raw `.bin`** → Memory › Load/Save Memory (Raw, 시작 주소 10000) 후 PC = 00010000 | 메시지 "Loaded 716 bytes starting at address 00010000", KEY0 로 시작 → HEX 에 시간이 증가, LEDR0 켜짐 (KEY IRQ 18 + 타이머 IRQ 16) |
| 3. 공 튀기기 | `--elf` → Load ELF | VGA 에 공이 움직이고 문자 버퍼의 BOUNCE 횟수가 증가 (더블 버퍼링 swap) |
| 2. 반응 속도 | `--elf` → Load ELF | KEY0 → "Wait for LEDR9..." → LEDR9 켜짐 → KEY0 → UART 에 "Reaction time: … ms", 9999 를 넘는 값은 HEX 에 9999 로 표시 (프로그램 설계대로) |

CPUlator Disassembly 창의 기계어(예: `00010000 04000137 lui sp, …`)도 `build/*.lst` 와 같았다.

| | |
|---|---|
| ![예제 4 로드 직후](img/cpulator_ex4_loaded.jpg) | ![예제 4 실행](img/cpulator_ex4_running.jpg) |
| 예제 4 ELF 로드 직후: PC = 00010000, 라벨 표시 | 예제 4 실행: HEX `AbCdEF`, LEDR 0x155, UART 응답 |
| ![예제 1 raw bin](img/cpulator_ex1_rawbin_running.jpg) | ![예제 3](img/cpulator_ex3_running.jpg) |
| 예제 1: raw `.bin` 로드 후 실행 중 | 예제 3: VGA 공 튀기기 |

![예제 2](img/cpulator_ex2_result.jpg)

---

## ⑥ 검증 방법 자체가 오류를 잡는지 확인

"모두 일치" 라는 결과가 비교 스크립트의 버그 때문일 수도 있으므로, 어셈블러에 **일부러 버그를 넣고** 돌려 봤다. B-type 인코딩에서 `imm[11]` 을 비트 7 대신 비트 8 에 넣도록 바꾸자:

```
[DIFF] examples/ex2_reaction.s: rvasm 796 바이트, LLVM 796 바이트
   0x00010060: rvasm FE050F63 (beq a0, zero, -2050)   LLVM FE050EE3 (beq a0, zero, -4)
   0x000100E8: rvasm FE050F63 (beq a0, zero, -2050)   LLVM FE050EE3 (beq a0, zero, -4)
   ...
```

뒤로 가는 분기(오프셋 −4)만 정확히 틀린 것으로 나왔고, 원래대로 돌리자 다시 모두 일치했다.

---

## 진행 중 발견한 문제와 수정

| # | 문제 | 원인 | 수정 |
|---|---|---|---|
| 1 | 과제 PDF 의 가상 명령 표에 `jal label → jal a0, label` | PDF 오타로 판단 (표준·GNU as·LLVM 모두 `ra`). 예제 1·2·4 가 `jal SUB` 후 `ret` 으로 돌아오므로 `a0` 이면 예제가 동작하지 않음 | `jal ra, label` 로 구현, 문서에 명시 |
| 2 | PDF 가상 명령 표에 없는 `csrs`, `bltz`, `bgtz` 가 예제에 있음 | — | 추가하고, 같은 계열(`csrc csrwi seqz snez sltz sgtz bgez blez tail`)도 함께 추가 |
| 3 | 예제에 수식(`1 << IRQ_TIMER`, `-'a' + 10` …)이 있음 | PDF 는 수식을 "구현 안 해도 됨" 으로 두었지만, AI 를 쓰면 예제가 모두 돌아야 함 | 수식 계산기 구현. 우선순위는 CPUlator 가 쓰는 GNU as 와 같게 |
| 4 | 문자 상수 정규식이 `'\''` 를 처리하지 못함 | 이스케이프 뒤 `[^']+` 패턴 | `\xHH`, `\NNN`, `\.` 을 나눠 처리 |
| 5 | 테스트에서 라벨 이름을 `t2` 로 썼다가 오류 | 어셈블러가 레지스터 이름을 라벨로 쓰지 못하게 막은 것이 **정상 동작** | 테스트의 라벨 이름을 `text2` 로 수정 |
| 6 | 테스트에서 data 시작 오프셋을 0x10 으로 가정 | text 가 비어 있으면 data 는 0x00010000 에서 바로 시작 | 테스트 기대값 수정 |
| 7 | 버그 주입 후 원래 코드로 돌렸는데도 DIFF | 파일 크기·수정 시각이 같아 Python 바이트코드 캐시(`__pycache__`)가 갱신되지 않음 | 캐시 삭제 후 재확인 → 일치 |
| 8 | CPUlator 가 raw binary 를 못 읽는 줄 알고 ELF 출력 추가 | 문서에는 ELF 만 나와 있었지만, 실제로는 Memory 창 › Load/Save Memory 에 Raw 로드 기능이 있음 | 두 방법 모두 지원하고 둘 다 실행 확인 |
| 9 | ELF 크기가 대부분 0 (4 KB 정렬 패딩) | 세그먼트 오프셋을 페이지(0x1000) 정렬 | 오프셋 0x60, 정렬 16 으로 줄임 (`llvm-readelf` 로 정상 확인, CPUlator 로드 확인) |
| 10 | Windows 메모장으로 저장한 소스(BOM)·CRLF | 첫 줄 앞에 `﻿` 가 붙음 | `utf-8-sig` 로 읽음. BOM+CRLF 로 바꾼 예제 2 가 원본과 같은 `.bin` 을 내는 것 확인 |
