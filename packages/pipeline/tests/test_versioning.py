from cortex_pipeline.versioning import parse_version_constraints


def test_simple_dash_range():
    v = parse_version_constraints("Supported on versions 7-9.")
    assert any(vc.op == "range" and vc.min_value == "7" and vc.max_value == "9"
               for vc in v)


def test_through_range_for_agent():
    v = parse_version_constraints("Cortex XDR agent versions 7 through 9 are supported.")
    agent = next(vc for vc in v if vc.field == "agent")
    assert agent.op == "range"
    assert agent.min_value == "7" and agent.max_value == "9"


def test_windows_and_newer():
    v = parse_version_constraints("Runs on Windows 10 and newer.")
    os = next(vc for vc in v if vc.field == "os")
    assert os.op == "ge"
    assert os.value == "10"


def test_windows_equal_when_no_qualifier():
    v = parse_version_constraints("Requires Windows 10.")
    os = next(vc for vc in v if vc.field == "os")
    assert os.op == "eq"


def test_macos_detected():
    v = parse_version_constraints("macOS 14 is the minimum.")
    assert any(vc.field == "os" and vc.value == "14" for vc in v)


def test_no_versions_in_plain_prose():
    assert parse_version_constraints("XSIAM supports UEBA out of the box.") == []
