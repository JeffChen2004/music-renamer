import pytest

from music_renamer_core import sanitize_windows_stem


def test_invalid_windows_characters_and_trailing_characters() -> None:
    assert sanitize_windows_stem('A<B>:C"D/E\\F|G?H*I. ') == (
        "A_B__C_D_E_F_G_H_I"
    )


@pytest.mark.parametrize("reserved", ["CON", "nul", "LPT1.mix"])
def test_reserved_windows_names(reserved: str) -> None:
    assert sanitize_windows_stem(reserved).endswith("_")

