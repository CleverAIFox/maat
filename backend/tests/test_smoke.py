"""패키지가 설치되고 불러와지는지 확인하는 연기 시험."""

import maat


def test_import() -> None:
    assert maat.__name__ == "maat"
