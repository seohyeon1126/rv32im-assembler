# 어셈블러 동작 상세 (설계 문서)

`rvasm.py` 한 파일(약 1,200줄, 표준 라이브러리만 사용)이 어셈블러 전체다. 이 문서는 소스 한 줄이 기계어 바이트가 되기까지의 과정을 단계별로 설명한다.

## 1. 전체 흐름

```
prog.s ──► Pass 0: 줄 분석 ──► Pass 1: 크기·주소 ──► 배치 ──► Pass 2: 인코딩 ──► prog.bin / prog.lst / prog.elf
           (라벨/명령/피연산자,    (위치 카운터,         (영역 시작     (명령 → 32비트,
            .equ 수집)              라벨 → 주소)          주소 결정)      데이터 기록, 오류 검사)
```

| 단계 | 함수 | 하는 일 |
|---|---|---|
| Pass 0 | `parse_lines` | 주석 제거 → 라벨(`이름:`) 떼기 → 첫 단어 = 명령/지시어, 나머지 = 쉼표로 나눈 피연산자. `.equ` 와 `.globl` 은 여기서 미리 모은다 (그래서 `.equ` 를 쓰는 곳보다 뒤에서 정의해도 된다) |
| Pass 1 | `pass_one`, `size_of` | 영역(.text/.data/.bss)별 위치 카운터를 따라가며 라벨에 (영역, 오프셋)을 매기고, 문장마다 크기를 정한다 |
| 배치 | `do_layout` | text = 0x00010000, data = text 끝을 16바이트로 올림, bss = data 끝을 16바이트로 올림 |
| Pass 2 | `pass_two`, `expand`, `emit_directive` | 모든 라벨 주소가 확정된 상태에서 명령을 인코딩하고 데이터를 영역별 바이트 배열에 기록 |
| 출력 | `binary`, `listing`, `assembler_elf` | text ‖ 0 패딩 ‖ data 를 이어 붙여 .bin 으로, 리스팅과 ELF 도 만든다 |

오류가 하나라도 있으면 `.bin`(과 `.elf`)을 만들지 않는다. 예전 실행에서 남은 `.bin` 이 있으면 지워서, 잘못된 옛 결과물을 CPUlator 에 올리는 실수를 막는다.

## 2. 줄 분석 (Pass 0)

한 줄 = `[라벨:]* [명령 또는 지시어 피연산자, …] [# 주석]`

- **주석 제거** (`strip_comment`): `#` 부터 줄 끝까지 지운다. 단, 따옴표 안의 `#` 은 주석이 아니다 (`li a0, '#'`, `.asciz "a#b"`).
- **라벨** (`LABEL_RE`): 줄 앞의 `이름:` 을 모두 떼어 낸다. 이름 규칙은 영문자·숫자·`_`·`.`·`$`, 숫자로 시작 불가, 대소문자 구분.
  라벨만 있는 줄, 한 줄에 라벨 여러 개(`a: b: nop`)도 된다.
- **명령/지시어**: 첫 단어를 소문자로 바꿔 비교한다 (`ADDI` 도 받음). 라벨과 심볼은 대소문자를 구분한다.
- **피연산자 나누기** (`split_operands`): 쉼표로 나누되 따옴표 안(`','`, `"a,b"`)과 괄호 안의 쉼표는 나누지 않는다.
- 줄바꿈은 LF/CRLF 모두 받고, BOM 이 붙은 UTF-8 파일(Windows 메모장)도 읽는다.

## 3. 수식 계산기 (`ExprParser`)

즉시값·오프셋·`.equ` 값·데이터 값 자리에 모두 같은 계산기를 쓴다. 과제 PDF 는 수식을 "지원하지 않아도 됨"으로 두었지만, 교수님 예제에 `(1 << IRQ_TIMER) | (1 << IRQ_KEY)`, `SCREEN_H * 512 / 4`, `-'a' + 10`, `0x80000000 | IRQ_TIMER` 같은 수식이 있어 구현했다.

| 요소 | 형식 |
|---|---|
| 숫자 | `123`, `0x7F`, `0b1010`, `'A'`, `'\n'`, `'\\'`, `'\x41'` |
| 이름 | `.equ` 상수, 라벨, 미리 정의된 심볼 5개 |
| 단항 | `-x`, `+x`, `~x` |
| 이항 (높음) | `*` `/` `%` `<<` `>>` |
| 이항 (중간) | `|` `&` `^` |
| 이항 (낮음) | `+` `-` |
| 괄호 | `( … )` |

**우선순위는 GNU as(CPUlator 가 쓰는 어셈블러)와 같다.** C 와 다른 점은 `|` `&` `^` 가 `+` `-` 보다 먼저 묶인다는 것 하나다 (`1 + 2 | 4` = `1 + (2|4)` = 7). 예제의 수식은 모두 괄호가 있거나 C 와 결과가 같다. 나눗셈은 C 처럼 0 방향으로 자른다.

계산기는 값과 함께 **"주소가 섞였는가"** 를 돌려준다. 라벨이나 미리 정의된 심볼이 들어가면 *주소*, 숫자와 `.equ` 상수만 있으면 *상수* 다. 이 구분은 두 곳에 쓰인다.

1. `li` 의 크기 결정 (아래 4절)
2. 분기·점프 대상: 주소면 `대상 − PC` 를 오프셋으로, 상수면 그 값을 오프셋 그대로 쓴다 (`beq a0, a1, 8` = PDF 의 "`beq a0, a1, +8`" 예). LLVM 과 같은 규칙이다.

`.equ` 는 처음 쓸 때 계산해 캐시하고, `A = B + 1`, `B = A + 1` 같은 순환 정의는 오류로 잡는다.

## 4. Pass 1: 크기와 주소

영역마다 위치 카운터가 따로 있고, 같은 영역 지시어가 여러 번 나오면 앞의 내용 뒤에 이어 붙인다. 파일 첫 부분에 지시어가 없으면 `.text` 로 시작한다.

| 문장 | 크기 |
|---|---|
| 일반 명령, 가상 명령 대부분 | 4 |
| `la` | 항상 8 (`auipc` + `addi`) |
| `li` | 값이 **지금 계산되는 상수**이고 −2048 ~ 2047 이면 4, 그 밖에는 8 |
| `.byte` / `.half` / `.word` | 1 / 2 / 4 × 값 개수 |
| `.ascii` / `.asciz` | 문자열 바이트 수 (`.asciz` 는 +1) |
| `.space n` | n (`n` 은 상수여야 함) |
| `.align k` | `(2^k − pc % 2^k) % 2^k` |

`li` 규칙의 핵심: Pass 1 에서 라벨 주소는 아직 정해지지 않았다 (특히 data 라벨은 text 크기가 정해져야 주소가 나온다). 그래서 **라벨·미리 정의된 심볼이 들어간 `li` 는 값이 작아도 항상 8바이트**로 잡는다. `.equ` 상수는 Pass 0 에서 모두 모아 두었으므로 Pass 1 에서 값을 알 수 있고, 작은 값이면 1명령으로 줄인다. Pass 1 에서 정한 크기는 `st.long_li` 로 기억해 두었다가 Pass 2 에서 그대로 따른다. Pass 2 에서 실제 만든 바이트 수가 Pass 1 의 크기와 다르면 "내부 오류"로 보고한다 (안전장치).

## 5. 메모리 배치

```
0x00010000  .text  ← _start (첫 명령이 진입점)
            (0 패딩)
ALIGN(16)   .data  ← _data_start      ─┐ 여기까지 prog.bin
ALIGN(16)   .bss   ← _bss_start       ─┘ (bss 는 파일에 없음)
            _bss_end
0x00040000  _stack_top
```

- `.align k` 로 16보다 큰 정렬을 요구한 영역은 그 영역의 시작도 그만큼 정렬한다 (영역 안의 정렬이 절대 주소에서도 맞도록).
- 미리 정의된 심볼 5개: `TEXT_START`(0x00010000), `_data_start`, `_bss_start`, `_bss_end`, `_stack_top`(0x00040000). 소스에서 라벨처럼 쓸 수 있고 (`li sp, _stack_top`, `.word _bss_end`), 다시 정의하면 오류.

## 6. Pass 2: 인코딩

### 6.1 포맷 6종 (`enc_r` … `enc_j`)

```
R  funct7[31:25] rs2[24:20] rs1[19:15] funct3[14:12] rd[11:7]       opcode[6:0]
I  imm[11:0]                rs1        funct3        rd             opcode
S  imm[11:5]     rs2        rs1        funct3        imm[4:0]       opcode
B  imm[12|10:5]  rs2        rs1        funct3        imm[4:1|11]    opcode
U  imm[31:12]                                        rd             opcode
J  imm[20|10:1|11|19:12]                             rd             opcode
```

B·J 는 오프셋을 정수로 먼저 구한 뒤 마스크와 시프트로 조각을 뽑아 배치한다.

```python
def enc_b(off, rs2, rs1, f3, op):
    o = off & 0x1FFF
    return (((o >> 12) & 1) << 31) | (((o >> 5) & 0x3F) << 25) | (rs2 << 20) | (rs1 << 15) \
         | (f3 << 12) | (((o >> 1) & 0xF) << 8) | (((o >> 11) & 1) << 7) | op
```

### 6.2 CPU 명령 56개

| 그룹 | 명령 | 포맷 / opcode |
|---|---|---|
| 정수 연산 10 | add sub sll slt sltu xor srl sra or and | R 0110011 |
| M 확장 8 | mul mulh mulhsu mulhu div divu rem remu | R 0110011, funct7 = 0000001 |
| 즉시값 연산 9 | addi slti sltiu xori ori andi slli srli srai | I 0010011 (시프트는 imm[11:5] 로 srli/srai 구분) |
| 로드 5 | lb lh lw lbu lhu | I 0000011 |
| 스토어 3 | sb sh sw | S 0100011 |
| 분기 6 | beq bne blt bge bltu bgeu | B 1100011 |
| 점프 2 | jal / jalr | J 1101111 / I 1100111 |
| 상위 즉시값 2 | lui auipc | U 0110111 / 0010111 |
| 시스템 3 | ecall ebreak fence | 고정 0x00000073, 0x00100073, 0x0FF0000F |
| CSR 6 | csrrw csrrs csrrc csrrwi csrrsi csrrci | I 1110011, imm = CSR 번호 |
| 특권 2 | mret wfi | 고정 0x30200073, 0x10500073 |

CSR 이름 9개(`mstatus mie mtvec mscratch mepc mcause mtval mip mhartid`)는 번호로 바꾸고, 그 밖에는 숫자(`0x7C0`)로 받는다.

`jalr` 은 `jalr rs` / `jalr rd, rs` / `jalr rd, imm(rs)` / `jalr rd, rs, imm` 네 형식을 받는다.

### 6.3 가상 명령

| 가상 명령 | 실제 명령 |
|---|---|
| `li rd, imm` | `addi rd, x0, imm` 또는 `lui rd, hi` + `addi rd, rd, lo` |
| `la rd, sym` | `auipc rd, hi` + `addi rd, rd, lo` (PC 상대) |
| `mv rd, rs` / `nop` | `addi rd, rs, 0` / `addi x0, x0, 0` |
| `not` / `neg` | `xori rd, rs, -1` / `sub rd, x0, rs` |
| `seqz` / `snez` / `sltz` / `sgtz` | `sltiu rd,rs,1` / `sltu rd,x0,rs` / `slt rd,rs,x0` / `slt rd,x0,rs` |
| `j L` / `jr rs` | `jal x0, L` / `jalr x0, 0(rs)` |
| `jal L` | `jal ra, L` |
| `call L` / `tail L` / `ret` | `jal ra, L` / `jal x0, L` / `jalr x0, 0(ra)` |
| `beqz bnez bltz bgez` rs, L | `beq/bne/blt/bge rs, x0, L` |
| `blez bgtz` rs, L | `bge/blt x0, rs, L` |
| `bgt ble bgtu bleu` a, b, L | `blt/bge/bltu/bgeu b, a, L` (순서 바꿈) |
| `csrr rd, csr` | `csrrs rd, csr, x0` |
| `csrw` / `csrs` / `csrc` csr, rs | `csrrw` / `csrrs` / `csrrc x0, csr, rs` |
| `csrwi` / `csrsi` / `csrci` csr, imm | `csrrwi` / `csrrsi` / `csrrci x0, csr, imm` |

PDF 표에 없던 `csrs`, `bltz`, `bgtz` 는 예제에서 쓰여 추가했고, 나머지(`csrc csrwi seqz snez sltz sgtz bgez blez tail`)는 같은 계열이라 함께 넣었다.

> **PDF 의 `jal label → jal a0, label` 은 오타로 보고 `jal ra, label` 로 구현했다.** RISC-V 표준(GNU as, LLVM 모두)이 `ra` 이고, 예제 1·2·4 가 `jal SUBROUTINE` 으로 호출한 뒤 `ret`(= `jalr x0, 0(ra)`)으로 돌아오므로 `a0` 이면 예제가 동작하지 않는다.

### 6.4 `li` / `la` 의 hi·lo 보정 (`hi_lo`)

`addi` 의 즉시값은 부호 있는 12비트라서, 하위 12비트가 0x800 이상이면 음수로 부호 확장된다. 이를 상쇄하려고 상위 20비트에 1을 더한다.

```python
s  = to_s32(v)              # 32비트 부호 있는 값으로
hi = (s + 0x800) >> 12      # 산술 시프트
lo = s - (hi << 12)         # -2048 ~ 2047
lui/auipc rd, hi & 0xFFFFF
addi      rd, rd, lo
```

- `li t0, 0x12345FFF` → hi = 0x12346, lo = −1 (PDF 예와 같음)
- `li t0, 0xFF200000` → `lui t0, 0xff200` + `addi t0, t0, 0` — **lo 가 0 이어도 addi 를 생략하지 않는다** (PDF 규칙. Pass 1 크기 계산이 단순해진다)
- `li t0, 0xFFFFFFFF` → −1 이므로 `addi t0, x0, -1` 1명령
- `la` 는 `delta = 주소(sym) − PC(auipc)` 로 같은 계산

### 6.5 범위 검사

| 자리 | 허용 범위 |
|---|---|
| I/S 즉시값·오프셋 | −2048 ~ 2047 |
| 시프트 양 | 0 ~ 31 |
| 분기 오프셋 | −4096 ~ 4094, 짝수 |
| `jal` 오프셋 | −1 MiB ~ 1 MiB − 2, 짝수 |
| `lui`/`auipc` | 0 ~ 0xFFFFF (음수는 −2^19 까지 허용) |
| CSR 번호 / 5비트 상수 | 0 ~ 0xFFF / 0 ~ 31 |
| `li` 값, `.word` | −2^31 ~ 2^32 − 1 |
| `.half` / `.byte` | −32768 ~ 65535 / −128 ~ 255 |

## 7. 지시어

| 지시어 | 구현 |
|---|---|
| `.text` `.data` `.bss` | 현재 영역 전환. `.bss` 에는 `.space` `.align` 과 라벨만 허용 (명령·값 지시어는 오류) |
| `.globl` / `.global` | 심볼 공개 표시 → 리스팅 심볼 표와 ELF 심볼에 G(전역) 표시 |
| `.equ` (`.set`) | 상수 정의. 재정의·라벨과 이름 충돌·레지스터 이름은 오류 |
| `.byte` `.half` `.word` | 리틀 엔디언. `.word label` 은 그 주소 (점프 테이블). `.half`/`.word` 가 정렬되지 않으면 경고 |
| `.ascii` `.asciz` | 이스케이프 `\n \t \r \0 \\ \" \' \b \f \v \a \e \xHH \NNN`. 쉼표로 여러 문자열 가능 |
| `.space n` | n 바이트 0 (`.bss` 에서는 크기만) |
| `.align k` | 2^k 경계로 올림, 0 으로 채움 (`.text` 안에서도 0) |

명령이 4의 배수가 아닌 주소에 놓이면 경고(`.align 2` 를 넣으라는 안내)를 낸다.

## 8. 출력

### prog.bin
`text ‖ 0 패딩 ‖ data` 의 진짜 바이트 (16진 텍스트 아님). 파일 오프셋 = 주소 − 0x00010000. 파일 끝 = data 끝이고 `.bss` 는 넣지 않는다.

### prog.lst
```
ADDR      CODE         INSTRUCTION / DATA                 LINE  SOURCE
00010000  00040137     lui sp, 0x40                         13  _start: li      sp, _stack_top
00010004  00010113     addi sp, sp, 0
00010028  FF1FF06F     jal zero, 0x00010018                 20          j       loop
0001002C               (패딩 4 바이트, 0)
00010030  00 00 00 00                                       22  count:  .word   0
```
- 가상 명령은 확장된 실제 명령을 모두 한 줄씩 보여 준다.
- 분기·점프는 오프셋 대신 **대상 절대 주소**를 보여 준다 (CPUlator Disassembly 창과 같은 표기라 비교가 쉽다).
- 영역별로 묶어 주소 순서대로 보여 주고, 끝에 심볼 표(이름, 값, T/D/B/=/P, G)를 붙인다.

### prog.elf (`--elf`)
`.bin` 바이트를 그대로 담은 ELF32 실행 파일. PT_LOAD 세그먼트 하나가 0x00010000 에 `.bin` 을 싣고, 메모리 크기는 `_bss_end` 까지라 bss 가 0 으로 채워진다. 진입점 = 0x00010000, 라벨은 `.symtab` 에 넣었다. CPUlator 의 *File → Load ELF* 로 불러오면 PC 와 라벨이 자동으로 잡힌다. `llvm-objcopy -O binary prog.elf` 결과가 `prog.bin` 과 같은 것을 테스트로 확인한다.

## 9. 오류 처리

오류는 `AsmError` 로 던지고, 문장 단위로 잡아 기록한 뒤 **다음 줄을 계속 처리**한다. 그래서 한 번 실행에 오류를 모두 보여 준다.

```
tests/errors/multiple_errors.s:4: 오류: addi 의 즉시값 5000 (0x1388) 이(가) 범위(-2048 ~ 2047)를 벗어남
    _start: addi    t0, t0, 5000         # 1. 즉시값 범위
tests/errors/multiple_errors.s:5: 오류: 피연산자 개수가 틀림: 3개가 필요한데 2개
    add     t0, t1               # 2. 피연산자 개수
tests/errors/multiple_errors.s:6: 오류: 미정의 심볼: 'nowhere'
    j       nowhere              # 3. 미정의 라벨
tests/errors/multiple_errors.s:7: 오류: 잘못된 레지스터: 'x40'
    lw      x40, 0(sp)           # 4. 잘못된 레지스터
rvasm: 오류 4개 — multiple_errors.bin 을(를) 만들지 않았습니다
```

잡는 오류: 미정의 라벨/심볼, 중복 라벨, `.equ` 재정의·순환 정의, 즉시값·오프셋·시프트·CSR·데이터 범위 초과, 분기/점프 거리 초과·홀수 오프셋, 잘못된 레지스터, 피연산자 개수, 메모리 피연산자 형식, 즉시값 자리의 레지스터, 수식 문법·0 나눗셈, 알 수 없는 명령·지시어, `.bss` 의 명령·값 지시어, 미리 정의된 심볼 재정의. (29개 오류 소스는 `tests/errors/`)
