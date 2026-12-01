# all_instructions.s — 구현 대상 CPU 명령 56개 + 가상 명령 + 수식 + 지시어를 한 번씩 이상 쓰는 검증용 소스
# (실행용이 아니라 인코딩 비교용. tools/llvm_crosscheck.py 로 LLVM 결과와 바이트 비교)

        .equ    BIG,     0x12345FFF          # li: hi = 0x12346, lo = -1 (PDF 예)
        .equ    NEG,     -123456
        .equ    SMALL,   2047
        .equ    LEDR,    0xFF200000
        .equ    MASK,    (1 << 4) | 0x3      # 수식
        .equ    CH,      'A'
        .globl  _start
        .text
_start:
# ---------------- R-type 18 (정수 10 + M 8) ----------------
        add     t0, a0, a1
        sub     t1, a2, a3
        sll     t2, a4, a5
        slt     s0, a6, a7
        sltu    s1, s2, s3
        xor     s4, s5, s6
        srl     s7, s8, s9
        sra     s10, s11, t3
        or      t4, t5, t6
        and     x1, x2, x3
        mul     s1, s1, t2
        mulh    a0, a1, a2
        mulhsu  a3, a4, a5
        mulhu   a6, a7, zero
        div     t0, t1, t2
        divu    t3, t4, t5
        rem     ra, sp, gp
        remu    a0, a0, a2
# ---------------- I-type: 즉시값 연산 9 ----------------
        addi    sp, sp, -16
        addi    t0, t0, 2047
        addi    t0, t0, -2048
        slti    t1, t2, -1
        sltiu   t1, t2, 100
        xori    a0, a1, -1
        ori     a0, a0, 0x20
        andi    t2, t2, 0x1FF
        slli    t0, t0, 31
        srli    t1, t1, 16
        srai    t2, t2, 1
# ---------------- 로드 5 · jalr ----------------
        lb      t0, -1(a0)
        lh      t1, 2(a1)
        lw      ra, 12(sp)
        lbu     t0, 0(a0)
        lhu     a2, 0(t0)
        lw      t0, (a0)                     # imm 생략 = 0
        lw      t0, MASK(sp)                 # .equ 오프셋
        lw      t0, -2048(sp)
        jalr    x0, 0(ra)
        jalr    ra, 4(t0)
        jalr    t1
        jalr    a0, a1, -8
# ---------------- S-type 3 ----------------
        sb      t1, 0(t0)
        sh      a2, -2(t4)
        sw      t0, 8(sp)                    # PDF 예: 0x00512423
        sw      t0, 2047(sp)
        sw      t0, -2048(sp)
# ---------------- B-type 6 (앞·뒤 방향) ----------------
back:   beq     a0, a1, fwd
        bne     a0, a1, back
        blt     t0, t1, fwd
        bge     t0, t1, back
        bltu    s0, s1, fwd
        bgeu    s0, s1, back
fwd:
# ---------------- U · J ----------------
        lui     t0, 0xFF200
        lui     t1, 0xFFFFF
        auipc   t1, 0
        auipc   t2, 0x12345
        jal     ra, func
        jal     x0, back
        jal     func                         # jal label = jal ra, label
# ---------------- 시스템 · CSR 8 ----------------
        ecall
        ebreak
        fence
        csrrw   zero, mtvec, t0
        csrrs   t0, mstatus, zero
        csrrc   t1, mie, t2
        csrrwi  zero, mscratch, 31
        csrrsi  zero, mstatus, 8
        csrrci  a0, mip, 1
        csrrs   t0, 0x7C0, zero              # 숫자 CSR
        csrrs   t0, mhartid, zero
        csrrs   t0, mepc, zero
        csrrs   t0, mcause, zero
        csrrs   t0, mtval, zero
        mret
        wfi
# ---------------- 가상 명령 ----------------
        li      a0, 0                        # 1 명령
        li      a0, -1
        li      a0, SMALL
        li      a0, -2048
        li      a0, 2048                     # 2 명령
        li      t0, BIG
        li      t0, NEG
        li      t0, LEDR                     # lo == 0 이어도 addi 를 생략하지 않음
        li      t0, 0x80000000
        li      t0, 0x7FFFFFFF
        li      t0, 0xFFFFFFFF               # = -1 → 1 명령
        li      t1, 0b1010101010
        li      a0, CH
        li      a0, ' '
        li      a0, '\n'
        li      t0, (1 << 16) | (1 << 18)
        li      t1, 120 * 512 / 4
        li      t2, -'a' + 10
        li      sp, _stack_top               # 미리 정의된 심볼 (주소 → 항상 2 명령)
        la      t0, msg
        la      t1, table
        la      t2, _start
        la      a0, _bss_start
        mv      a0, s0
        nop
        not     t0, t1
        neg     t0, t1
        seqz    a0, a1
        snez    a0, a1
        sltz    a0, a1
        sgtz    a0, a1
        j       back
        jr      t0
        call    func
        tail    func
        beqz    a0, back
        bnez    a0, fwd
        bltz    a0, back
        bgez    a0, fwd
        blez    a0, back
        bgtz    a0, fwd
        bgt     t0, t1, back
        ble     t0, t1, fwd
        bgtu    t0, t1, back
        bleu    t0, t1, fwd
        csrr    t0, mcause
        csrw    mtvec, t0
        csrs    mie, t0
        csrc    mie, t0
        csrwi   mscratch, 5
        csrsi   mstatus, 0x8
        csrci   mstatus, 8
        addi    a0, a0, -'0'
        addi    a0, a0, -'a' + 10
func:   ret

# ---------------- 지시어 ----------------
        .data
table:  .word   back, fwd, func              # 라벨 → 주소 (점프 테이블)
ntask:  .word   3, -1, 0xFFFFFFFF, LEDR
flags:  .byte   1, 0, 1, -128, 255, 'z'
        .align  1
period: .half   100, 250, -32768, 65535
msg:    .asciz  "hi\tthere\n"
raw:    .ascii  "ab", "c\\d\"e\0"
        .align  2
words:  .word   _data_start, _bss_end, TEXT_START
        .space  5
        .align  4
end:    .byte   0x7F

        .text                                # 다시 text — 앞의 text 뒤에 이어 붙는다
more:   addi    t0, t0, 1
        j       more

        .bss
        .align  4
buf:    .space  128
tcb:    .space  64
