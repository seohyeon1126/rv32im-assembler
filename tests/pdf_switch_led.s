# pdf_switch_led.s — 과제 PDF 의 "예제: 스위치 → LED, 카운터 증가" (1차 목표)
#  - .equ 상수를 li 의 즉시값으로 사용 (32비트 → lui+addi)
#  - 미리 정의된 심볼 _stack_top
#  - la 의 PC 상대 계산, call/ret/j 가상 명령
#  - 전방 참조 (show 는 뒤에 정의됨)
#  - text 뒤에 data 를 이어 붙인 배치
        .equ    LEDR, 0xFF200000
        .equ    SW,   0xFF200040
        .globl  _start
        .text
_start: li      sp, _stack_top
        li      s0, SW
        li      s1, LEDR
        la      s2, count
main:   lw      a0, 0(s0)            # 스위치
        call    show
        lw      t0, 0(s2)
        addi    t0, t0, 1
        sw      t0, 0(s2)            # count++
        j       main
show:   sw      a0, 0(s1)            # LED 출력
        ret
        .data
count:  .word   0
