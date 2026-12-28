CFLAGS ?= -std=c11 -O2 -Wall -Wextra -Werror -pedantic
PYTHON ?= python3
stx: stx.c
	$(CC) $(CFLAGS) $< -o $@
.PHONY: test demo clean
test: stx
	$(PYTHON) -B check.py
	$(PYTHON) -B -m unittest -v test_guardian test_audit test_monitor
demo: stx
	$(PYTHON) -B guardian.py --demo
clean:
	rm -f stx
