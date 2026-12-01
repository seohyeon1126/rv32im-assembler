# expect-count: 4
# 오류가 여러 개여도 한 번에 모두 보고하고, .bin 은 만들지 않는다
        .text
_start: addi    t0, t0, 5000         # 1. 즉시값 범위
        add     t0, t1               # 2. 피연산자 개수
        j       nowhere              # 3. 미정의 라벨
        lw      x40, 0(sp)           # 4. 잘못된 레지스터
        nop                          # (정상)
