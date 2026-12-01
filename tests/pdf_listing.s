# pdf_listing.s — 과제 PDF '출력 형식' 페이지의 prog.lst 예시를 재현하는 소스
# 기대 결과 (PDF):
#   00010000 00040137  _start: li sp, _stack_top     00010018 00032383  loop: lw t2, 0(t1)
#   00010004 00010113                                0001001C 00138393        addi t2, t2, 1
#   00010008 FF2002B7          li t0, LEDR           00010020 00732023        sw t2, 0(t1)
#   0001000C 00028293                                00010024 0072A023        sw t2, 0(t0)
#   00010010 00000317          la t1, count          00010028 FF1FF06F        j loop
#   00010014 02030313                                0001002C 00000000        (패딩)
#                                                    00010030 00000000  count: .word 0
        .equ    LEDR, 0xFF200000
        .globl  _start
        .text
_start: li      sp, _stack_top
        li      t0, LEDR
        la      t1, count
loop:   lw      t2, 0(t1)
        addi    t2, t2, 1
        sw      t2, 0(t1)
        sw      t2, 0(t0)
        j       loop
        .data
count:  .word   0
