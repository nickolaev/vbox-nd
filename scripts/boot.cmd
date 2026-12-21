if setenv mainargs "${bootargs}" && printenv mainargs; then
    if mw.b 80000000 0 @KERNEL_SIZE@ &&
       setenv filesize 0 &&
       fatload usb 0:1 80000000 /MAINSSH/KERNEL.IMG @KERNEL_LIMIT@ &&
       itest.l 0${filesize} == @KERNEL_SIZE@ &&
       crc32 80000000 @KERNEL_SIZE@ 803ffffc &&
       itest.l *803ffffc == @KERNEL_CRC@ &&
       mw.b 84000000 0 @ROOT_SIZE@ &&
       setenv filesize 0 &&
       fatload usb 0:1 84000000 /MAINSSH/ROOTFS.IMG @ROOT_LIMIT@ &&
       itest.l 0${filesize} == @ROOT_SIZE@ &&
       crc32 84000000 @ROOT_SIZE@ 803ffffc &&
       itest.l *803ffffc == @ROOT_CRC@ &&
       setenv bootargs "${mainargs} vbox.boot=MAINSSH"; then
        bootm 80000000 84000000;
    fi;
    if mw.b 80000000 0 3b7033 &&
       mw.b 84000000 0 1a1a3c4 &&
       nand read.e 80000000 07be0000 20000 &&
       crc32 80000000 c1 803ffffc &&
       itest.l *803ffffc == 5638de8f &&
       autoscr 80000000 &&
       nand read.e 80000000 01000000 400000 &&
       crc32 80000000 3b7033 803ffffc &&
       itest.l *803ffffc == 82ab736c &&
       nand read.e 84000000 01400000 02c00000 &&
       crc32 84000000 1a1a3c4 803ffffc &&
       itest.l *803ffffc == 30d96c57 &&
       setenv bootargs "${mainargs} vbox.boot=NAND"; then
        bootm 80000000 84000000;
    fi;
    echo MAINSSH boot failed;
fi
