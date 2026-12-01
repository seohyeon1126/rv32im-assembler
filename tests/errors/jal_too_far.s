# expect: jal 점프 거리
_start: jal     far
        .space  0x100000
far:    nop
