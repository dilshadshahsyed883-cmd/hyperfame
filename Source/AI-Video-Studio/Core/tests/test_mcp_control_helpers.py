import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.powershell_mcp_control import make_server_block, replace_toml_section, profile_path


def test_make_server_block():
    block = make_server_block("powershell", r"C:\Python\python.exe", r"C:\HyperFame\Core")
    assert "[mcp_servers.powershell]" in block
    assert "powershell_mcp.server" in block
    assert 'default_tools_approval_mode = "prompt"' in block


def test_replace_preserves_other_sections():
    original = '''[model]
name = "gpt"

[mcp_servers.powershell]
command = "old"

[other]
flag = true
'''
    block = make_server_block("powershell", "python.exe", "C:/app/Core")
    updated = replace_toml_section(original, "mcp_servers.powershell", block)
    assert "[model]" in updated and "[other]" in updated
    assert 'command = "old"' not in updated
    assert updated.count("[mcp_servers.powershell]") == 1


def test_profile_validation():
    try:
        profile_path("../bad")
    except ValueError:
        pass
    else:
        raise AssertionError("unsafe profile name accepted")


if __name__ == "__main__":
    test_make_server_block()
    test_replace_preserves_other_sections()
    test_profile_validation()
    print("PASS: MCP config block generation")
    print("PASS: existing TOML sections preserved")
    print("PASS: tunnel profile validation")
