
from pathlib import Path
import os
import shutil
import subprocess
import tempfile

root = Path.cwd()
src = (root / "firmware/src/main.cpp").read_text(encoding="utf-8")
assert "test.mosquitto.org" not in src and "Wokwi-GUEST" not in src
for identifier in ["MFRC522", "TOPIC_ACK", "validRequestId", "checkCommand", "MQTT_USER", "MQTT_PASSWORD"]:
    assert identifier in src, identifier

with tempfile.TemporaryDirectory(prefix="sl23-firmware-") as d:
    scratch = Path(d)
    check = scratch / "policy.cpp"
    check.write_text(r'''
#include <stdint.h>
#include <assert.h>
#include "smartlock_protocol.h"
using namespace smartlock;
int main() {
    const char *here = "1234567890abcdef1234567890abcdef";
    const char *away = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    assert(validRequestId("abcdef1234567890abcdef12"));
    assert(!validRequestId("abcdef1234567890abcd"));
    assert(!validRequestId("ABCDEF1234567890ABCDEF12"));
    assert(parseCommand("UNLOCK") == Command::Unlock);
    assert(parseCommand("LOCK") == Command::Lock);
    assert(parseCommand("DENY") == Command::Deny);
    assert(parseCommand("unlock") == Command::Invalid);
    assert(checkCommand(Command::Unlock, "web", here, here, 100, 8100, 200, true, false)==Decision::Accept);
    assert(checkCommand(Command::Unlock, "face", here, here, 100, 8100, 200, true, false)==Decision::Accept);
    assert(checkCommand(Command::Unlock, "rfid", here, here, 100, 8100, 200, true, false)==Decision::Accept);
    assert(checkCommand(Command::Lock, "web", here, here, 100, 8100, 200, true, false)==Decision::Accept);
    assert(checkCommand(Command::Deny, "rfid", here, here, 100, 8100, 200, false, false)==Decision::Accept);
    assert(checkCommand(Command::Deny, "web", here, here, 100, 8100, 200, true, false)!=Decision::Accept);
    assert(checkCommand(Command::Unlock, "WEB", here, here, 100, 8100, 200, true, false)!=Decision::Accept);
    assert(checkCommand(Command::Lock, "face", here, here, 100, 8100, 200, true, false)!=Decision::Accept);
    assert(checkCommand(Command::Lock, "rfid", here, here, 100, 8100, 200, true, false)!=Decision::Accept);
    assert(checkCommand(Command::Unlock, "web", away, here, 100, 8100, 200, true, false)!=Decision::Accept);
    assert(checkCommand(Command::Unlock, "web", here, here, 100, 8101, 200, true, false)!=Decision::Accept);
    assert(checkCommand(Command::Unlock, "web", here, here, 100, 8100, 8100, true, false)!=Decision::Accept);
    assert(checkCommand(Command::Unlock, "web", here, here, 1400, 9000, 300, true, false)!=Decision::Accept);
    assert(checkCommand(Command::Lock, "web", here, here, 100, 8100, 200, false, false)!=Decision::Accept);
    assert(checkCommand(Command::Unlock, "web", here, here, 100, 8100, 200, false, false)!=Decision::Accept);
    assert(checkCommand(Command::Unlock, "web", here, here, 100, 8100, 200, true, true)!=Decision::Accept);
}
''', encoding="utf-8")
    compiler = shutil.which("g++")
    if compiler is None:
        raise RuntimeError("Host C++ compiler missing")
    binary = scratch / "policy.exe"
    subprocess.run([compiler, "-std=c++11", "-Wall", "-Wextra", "-Werror", "-I", str(root/"firmware/include"), str(check), "-o", str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
    print("PASS: command policy native boundaries", flush=True)
    build = scratch / "firmware"
    build.mkdir()
    for name in ("src", "include"):
        shutil.copytree(root / "firmware" / name, build / name, ignore=shutil.ignore_patterns("wifi_secrets.h"))
    shutil.copyfile(root / "firmware/platformio.ini", build / "platformio.ini")
    pio = Path(os.environ["USERPROFILE"]) / ".platformio/penv/Scripts/pio.exe"
    if not pio.is_file():
        raise RuntimeError("PlatformIO not available")
    build_env = dict(os.environ)
    downloads = Path(tempfile.gettempdir()) / "sl23-main-platformio-libdeps"
    build_env["PLATFORMIO_LIBDEPS_DIR"] = str(downloads)
    subprocess.run([str(pio), "run", "-d", str(build), "-j", "4"], check=True, env=build_env)
