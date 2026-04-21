addi sp, x0, 128
addi t0, x0, 1
addi t1, x0, 2
beq  t0, t1, 8
addi t2, x0, 9
addi t3, x0, 7
sw   t2, 0(sp)
sw   t3, 4(sp)
