import importlib
import sys

LIBS = ["aiohttp", "httpx", "requests", "Crypto.Cipher.AES", "google.protobuf",
        "protobuf_decoder", "colorama", "google_play_scraper", "urllib3"]


def run():
    names = LIBS + ["JXEFF_pb2", "JXETeam_pb2", "StartMatch_pb2",
                    "infoClan_pb2", "reqClan_pb2", "thunderFF_pb2"]
    lines = ["Python " + sys.version.split()[0]]
    failed = 0
    for name in names:
        try:
            importlib.import_module(name)
            lines.append("OK    " + name)
        except Exception as e:
            failed += 1
            lines.append("FAIL  %s: %r" % (name, e))
    lines.insert(0, "ALL OK" if not failed else "%d FAILED" % failed)
    return "\n".join(lines)
