# expect: 순환 정의
        .equ    A, B + 1
        .equ    B, A + 1
        li      t0, A
