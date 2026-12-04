from __future__ import annotations

import pytest

from aliasedit_cli.model import AliasChange
from aliasedit_cli.protocol import encode_result


def test_protocol_encodes_values_as_nul_delimited_data() -> None:
    data = encode_result(
        [
            AliasChange("changed", "old\nvalue", "new 'value'"),
            AliasChange("removed", "to remove", None),
            AliasChange("created", None, "$(literal)"),
        ],
        0,
    )

    assert data.startswith(b"ALIASEDIT/1\0")
    assert data.endswith(b"END\0" + b"0\0\0\0\0\0")
    assert b"old\nvalue\0" in data
    assert b"new 'value'\0" in data
    assert b"$(literal)\0" in data


@pytest.mark.parametrize("status", [1, 3, 4])
def test_non_success_status_cannot_carry_changes(status: int) -> None:
    with pytest.raises(ValueError, match="cannot contain"):
        encode_result([AliasChange("name", None, "value")], status)


def test_nul_values_are_rejected_by_protocol_model() -> None:
    with pytest.raises(ValueError, match="NUL"):
        encode_result([AliasChange("name", None, "bad\0value")], 0)
