"""Matching / missing / wrong-digest controls for engine-artifact verification."""
import hashlib
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_wheel_sha256.sh"

def _wheel(tmp_path, name="fair_bioheaders_tools-0.5.0-cp39-abi3-x.whl", data=b"PK\x03\x04fake"):
    w = tmp_path / name
    w.write_bytes(data)
    return w, name

def run(script_args):
    return subprocess.run(["bash", str(SCRIPT), *map(str, script_args)], capture_output=True, text=True)

def test_matching_digest_accepted(tmp_path):
    w, name = _wheel(tmp_path)
    sums = tmp_path / "SHA256SUMS"
    digest = hashlib.sha256(w.read_bytes()).hexdigest()
    sums.write_text(f"{digest}  {name}\n")
    r = run([w, sums])
    assert r.returncode == 0, r.stderr
    assert "verified" in r.stdout

def test_missing_manifest_entry_rejected(tmp_path):
    w, name = _wheel(tmp_path)
    sums = tmp_path / "SHA256SUMS"
    sums.write_text("0" * 64 + "  other.whl\n")
    r = run([w, sums])
    assert r.returncode != 0

def test_missing_manifest_file_rejected(tmp_path):
    w, name = _wheel(tmp_path)
    r = run([w, tmp_path / "nope" / "SHA256SUMS"])
    assert r.returncode != 0

def test_wrong_digest_rejected(tmp_path):
    w, name = _wheel(tmp_path)
    sums = tmp_path / "SHA256SUMS"
    sums.write_text("f" * 64 + f"  {name}\n")
    r = run([w, sums])
    assert r.returncode != 0

def test_missing_wheel_rejected(tmp_path):
    sums = tmp_path / "SHA256SUMS"; sums.write_text("x  y\n")
    r = run([tmp_path / "absent.whl", sums])
    assert r.returncode != 0

def test_duplicate_entries_rejected(tmp_path):
    w, name = _wheel(tmp_path)
    digest = hashlib.sha256(w.read_bytes()).hexdigest()
    sums = tmp_path / "SHA256SUMS"
    sums.write_text(f"{digest}  {name}\n{digest}  {name}\n")
    r = run([w, sums])
    assert r.returncode != 0

def test_invalid_hex_digest_rejected(tmp_path):
    w, name = _wheel(tmp_path)
    sums = tmp_path / "SHA256SUMS"
    sums.write_text("not-a-hex-digest  " + name + "\n")
    r = run([w, sums])
    assert r.returncode != 0
