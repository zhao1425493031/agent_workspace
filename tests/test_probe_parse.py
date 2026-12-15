from backend.runtime.probe_parse import build_summary, parse_check


def test_parse_loadavg():
    p = parse_check("load", True, "0.15 0.10 0.05 1/120 999")
    assert p["load1"] == 0.15
    assert p["level"] == "ok"


def test_parse_disk_df():
    text = """Filesystem Size Used Avail Use% Mounted on
tmpfs 1.8G 0 1.8G 0% /dev
/dev/sda1 40G 18G 20G 48% /
/dev/sdb1 100G 96G 4G 96% /data
"""
    p = parse_check("disk", True, text)
    assert p["max_used_pct"] == 96
    assert p["level"] == "error"


def test_parse_memory_free():
    text = """              total        used        free
Mem:          16000        9000        1000
Swap:          2000           0        2000
"""
    p = parse_check("memory", True, text)
    assert p["used_pct"] == 56.2 or abs(p["used_pct"] - 56.25) < 1
    assert p["level"] == "ok"


def test_parse_uptime_human():
    p = parse_check("uptime", True, " 14:07:15 up 50 days,  2:34,  1 user,  load average: 0.00, 0.00, 0.00")
    assert p["uptime_days"] == 50
    assert "50天" in p["uptime_human"]
    assert p["load1"] == 0.0


def test_build_summary_levels():
    checks = {
        "load": parse_check("load", True, "1.0 1.0 1.0"),
        "disk": parse_check("disk", True, "/dev/sda1 40G 18G 20G 48% /"),
        "memory": parse_check("memory", True, "Mem: 1000 200 100"),
    }
    s = build_summary(checks)
    assert s["level"] == "ok"
    assert "负载" in s["headline"]
