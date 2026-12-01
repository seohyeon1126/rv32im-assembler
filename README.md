# rvasm — 최소 기능 RV32IM 어셈블러

어셈블리 소스(`.s`)를 읽어 CPU 가 바로 실행할 수 있는 raw 바이너리(`.bin`)를 만드는 2-pass 어셈블러.
CPUlator `rv32-de10-lite` 에서 **0x00010000 에 로드해 실행**하는 것을 목표로 한다.

- RV32I + M + Zicsr + `mret`/`wfi` — **CPU 명령 56개**, 가상 명령 32종, 지시어 11종
- 출력: `prog.bin` (text ‖ 패딩 ‖ data), `prog.lst` (주소·기계어·확장 명령·소스·심볼 표), `prog.elf` (선택)
- Python 3.9 이상 (3.11 · 3.12 · 3.13 에서 테스트), **표준 라이브러리만** 사용 — 설치할 것 없음
- 수업 예제 4개 모두 어셈블 → LLVM 결과와 **바이트 단위 일치** → CPUlator 에서 **실행 확인**

## 빠른 시작

```bash
python3 rvasm.py examples/ex4_shell.s            # → ex4_shell.bin, ex4_shell.lst
python3 rvasm.py examples/ex4_shell.s --elf      # + ex4_shell.elf (CPUlator File › Load ELF 용)
python3 rvasm.py prog.s -o out/prog.bin --no-lst # 출력 경로 지정, 리스팅 생략

python3 tools/build_examples.py                  # 예제 전부 → build/
python3 tests/run_tests.py                       # 자동 테스트 (LLVM 이 있으면 교차 검증까지)
```

Windows 에서는 `python3` 대신 `python` 또는 `py`.

오류가 있으면 줄 번호와 함께 **모두** 보여 주고 `.bin` 을 만들지 않는다.

```
prog.s:4: 오류: addi 의 즉시값 5000 (0x1388) 이(가) 범위(-2048 ~ 2047)를 벗어남
    _start: addi    t0, t0, 5000
prog.s:6: 오류: 미정의 심볼: 'nowhere'
    j       nowhere
rvasm: 오류 2개 — prog.bin 을(를) 만들지 않았습니다
```

## CPUlator 에서 실행하기

[cpulator.01xz.net/?sys=rv32-de10-lite](https://cpulator.01xz.net/?sys=rv32-de10-lite) 를 연다.

### 방법 A — raw `.bin` 그대로 (과제 PDF 의 방식)
1. 아래 탭에서 **Memory (Ctrl-M)** 창을 연다 → 위쪽 메뉴의 **Load/Save Memory...**
2. Format: **Raw**, Load 의 Start address: **10000** → **Load from file ...** → `prog.bin` 선택
   (Messages 창에 `Loaded N bytes starting at address 00010000`)
3. **Registers** 창에서 `pc` 값을 더블클릭 → `00010000` 입력 → Enter
4. **Continue (F3)**

### 방법 B — ELF (`--elf`)
1. **File › Load ELF...** → `prog.elf` 선택
   (Messages 창에 `Code and data loaded from ELF executable into memory`)
2. PC 가 자동으로 00010000 이 되고, Disassembly 창에 라벨(`_start`, `MAIN_LOOP` …)이 보인다
3. **Continue (F3)**

`prog.elf` 는 `prog.bin` 과 같은 바이트를 0x00010000 에 싣는 포장일 뿐이다 (`llvm-objcopy -O binary prog.elf` = `prog.bin` 을 테스트로 확인).

### 예제별 확인 포인트

| 예제 | 실행 후 할 것 | 보이는 것 |
|---|---|---|
| `ex1_stopwatch` | KEY0 눌렀다 떼기 / KEY1 | HEX 에 분:초.1/100초, LEDR0 = 동작 중 / 0 으로 리셋 |
| `ex2_reaction` | KEY0 → LEDR9 켜지면 KEY0 | JTAG UART 와 HEX 에 반응 시간(ms), 너무 일찍 누르면 `FAIL` |
| `ex3_bounce` | SW2-0 으로 속도, KEY0 색, KEY1 리셋 | VGA 에 공, 문자 버퍼에 BOUNCE/SPEED |
| `ex4_shell` | JTAG UART 창을 클릭하고 `HELP`, `LED 0x155`, `HEX 1234`, `SW`, `TIMER 500` | 터미널 응답, LEDR, HEX, 500 ms 마다 LEDR9 토글 |

## 저장소 구조

```
rvasm.py                  어셈블러 (이 파일 하나로 동작)
examples/                 수업 예제 4개 (원본 그대로)
build/                    예제·PDF 예제를 어셈블한 결과 (.bin .lst .elf)
tests/
  run_tests.py            자동 테스트 15개
  all_instructions.s      CPU 명령 56개 + 가상 명령 + 지시어를 모두 쓰는 소스
  pdf_listing.s           과제 PDF '출력 형식' 의 리스팅 예시 재현
  pdf_switch_led.s        과제 PDF '스위치 → LED' 예제
  errors/*.s              오류가 나야 하는 소스 30개 (첫 줄 # expect: 기대 오류)
tools/
  llvm_crosscheck.py      LLVM(llvm-mc + ld.lld) 결과와 바이트 비교
  build_examples.py       examples → build/
docs/
  DESIGN.md               어셈블러 동작 상세 (파이프라인, 인코딩, li/la 보정, 지시어, 출력)
  VERIFICATION.md         검증 과정과 결과, 발견한 문제와 수정
  AI_USAGE.md             AI 사용 내역과 프롬프트
  img/                    CPUlator 실행 화면
```

## 구현 범위

| 분류 | 내용 |
|---|---|
| CPU 명령 56 | R: `add sub sll slt sltu xor srl sra or and mul mulh mulhsu mulhu div divu rem remu` · I: `addi slti sltiu xori ori andi slli srli srai lb lh lw lbu lhu jalr` · S: `sb sh sw` · B: `beq bne blt bge bltu bgeu` · U/J: `lui auipc jal` · 시스템: `ecall ebreak fence` · CSR: `csrrw csrrs csrrc csrrwi csrrsi csrrci` · 특권: `mret wfi` |
| 가상 명령 | `li la mv nop not neg seqz snez sltz sgtz j jr jal(1개) call tail ret beqz bnez bltz bgez blez bgtz bgt ble bgtu bleu csrr csrw csrs csrc csrwi csrsi csrci` |
| 지시어 | `.text .data .bss .globl(.global) .equ(.set) .byte .half .word .ascii .asciz .space .align` |
| 숫자·수식 | 10/16(`0x`)/2(`0b`)진수, 문자 상수 `'A'` `'\n'`, `.equ` 이름, 라벨, `+ - * / % << >> & | ^ ~ ( )` |
| 미리 정의 심볼 | `TEXT_START`=0x00010000, `_data_start`, `_bss_start`, `_bss_end`, `_stack_top`=0x00040000 |
| CSR 이름 | `mstatus mie mtvec mscratch mepc mcause mtval mip mhartid` (그 외는 숫자) |
| 메모리 배치 | text @0x00010000 → data @ALIGN(16) → bss @ALIGN(16), `.bss` 는 파일에 넣지 않음 |

지원하지 않는 것 (오류로 처리): F/D/A/C 확장, `%hi()`/`%lo()`, 지역 라벨 `1:`/`1b`, 매크로, `.section` 등 — 과제 PDF 의 "구현하지 않아도 되는 것".

## 과제 PDF 와 다르게 정한 점 / 참고

- **`jal label` 은 `jal ra, label`** 로 확장한다. PDF 표의 `jal a0, label` 은 오타로 판단했다 (표준이 `ra`, 예제가 `jal SUB` 후 `ret` 으로 복귀).
- 수식 우선순위는 CPUlator 가 쓰는 **GNU as 와 같다**: `* / % << >>` > `| & ^` > `+ -`. (C 와 다른 점: `1 + 2 | 4` = 7)
- 숫자만 쓴 분기 대상(`beq a0, a1, 8`)은 **오프셋**으로 본다 (PDF 의 `+8` 예와 같음). 라벨이 들어가면 대상 주소.
- `li` 는 값이 앞에서 정한 상수이고 −2048~2047 이면 1명령, 아니면 항상 2명령(`lo == 0` 이어도 `addi` 유지). 라벨이 들어간 `li` 는 항상 2명령.
- `.half`/`.word`/명령이 정렬되지 않은 주소에 놓이면 경고만 내고 계속한다.

자세한 내용은 [docs/DESIGN.md](docs/DESIGN.md), 검증은 [docs/VERIFICATION.md](docs/VERIFICATION.md).
