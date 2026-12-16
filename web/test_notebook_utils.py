#!/usr/bin/env python3
import sys

sys.path.append("/code/hoja_dog_integrated/web")

import main


def main_test():
    assert main._is_valid_notebook_id("personal:U123")
    assert main._is_valid_notebook_id("group:Cabc123")
    assert not main._is_valid_notebook_id("group:")

    ntype, owner = main._parse_notebook_id("group:C001")
    assert ntype == "group"
    assert owner == "C001"

    safe = main._safe_table_id("Cxxx-123", prefix="g_")
    assert safe.startswith("g_")
    assert "-" not in safe

    print("RESULT=PASS: notebook utils")


if __name__ == "__main__":
    main_test()
