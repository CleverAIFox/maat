# 필수 검사가 병합을 막는지 보려고 일부러 실패시킨다. 병합하지 않고 PR을 닫는다.
def test_gate_probe_fails_on_purpose() -> None:
    raise AssertionError("필수 검사 확인용")
