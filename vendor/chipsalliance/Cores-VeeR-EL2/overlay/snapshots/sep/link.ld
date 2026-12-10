/*
 Copyright 2019-2026 Western Digital Corporation or its affiliates.
 Copyright 2022-2026 Antmicro <www.antmicro.com>

 SPDX-License-Identifier: Apache-2.0
 Licensed under the Apache License, Version 2.0, see LICENSE for details.

 This is an automatically generated file by kqin on Thu Dec  3 18:59:49 EST 2026

 cmd:    veer -snapshot=sep -set=user_mode=1 -set=btb_enabled=0 -set=bht_size=32 -set=dccm_enable=1 -set=dccm_num_banks=2 -set=dccm_region=0xC -set=dccm_offset=0x0004_0000 -set=dccm_size=128 -set=dma_buf_depth=4 -set=dma_bus_tag=6 -set=fast_interrupt_redirect=1 -set=icache_enable=0 -set=iccm_enable=1 -set=iccm_region=0xC -set=iccm_offset=0x0000_0000 -set=iccm_size=256 -set=iccm_num_banks=4 -set=lsu_stbuf_depth=4 -set=lsu_num_nbload=4 -set=load_to_use_plus1=1 -set=pic_2cycle=1 -set=pic_region=0xC -set=pic_offset=0x0008_0000 -set=pic_size=32 -set=pic_total_int=255 -set=dma_buf_depth=4 -set=timer_legal_en=1 -set=bitmanip_zba=1 -set=bitmanip_zbb=1 -set=bitmanip_zbc=1 -set=bitmanip_zbe=1 -set=bitmanip_zbf=0 -set=bitmanip_zbp=0 -set=bitmanip_zbr=0 -set=bitmanip_zbs=0 -set=fpga_optimize=0 -set=text_in_iccm=1 -set=pmp_entries=16 -set=smepmp=1 -set=lockstep_enable=0 -set=lockstep_regfile_enable=0 -set=inst_access_enable0=1 -set=inst_access_addr0=0x10000000 -set=inst_access_mask0=0x0003ffff -set=inst_access_enable1=1 -set=inst_access_addr1=0x10400000 -set=inst_access_mask1=0x0000ffff 

*/
OUTPUT_ARCH( "riscv" )
ENTRY(_start)

SECTIONS
{
  . = 0x80000000;
  .text.init .  : { *(.text.init) }
  
  .text . : { *(.text) }
  _end = .;
  . = 0xf0580000;
  .data.io .  : { *(.data.io) }
    . = 0xc0040000 ;
  .data  :  ALIGN(0x800) { *(.*data) *(.rodata*)}
  .bss :  {BSS_START = .; *(.*bss)}
  BSS_END = .;
  STACK = ALIGN(16) + 0x1000;
  
    . = 0xfffffff8; .data.ctl : { LONG(0xc0040000); LONG(STACK) }
}

