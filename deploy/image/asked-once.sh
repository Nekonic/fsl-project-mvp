#!/bin/sh
judge=/opt/range/reset
[ ! -e "$judge" ] || exec timeout 120 "$judge"
