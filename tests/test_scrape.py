#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Host tests of the scraper, pp-scrape (src/scrape/pp_scrape.c), against a stand-in ScreenScraper
(tests/scrape/fake_screenscraper.py: HTTPS with a test CA, the host's curl). Never the real API, never a real key:
out/host/pp-scrape-host is built with tests/scrape/fake-key.env (make scrape-host).

Run with: python3 -I tests/test_scrape.py"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BIN = os.path.join(ROOT, "out", "host", "pp-scrape-host")
NOKEY_BIN = os.path.join(ROOT, "out", "host", "pp-scrape-nokey")
FAKE = os.path.join(HERE, "scrape", "fake_screenscraper.py")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.dont_write_bytecode = True
import ss_key  # noqa: E402
import ss_key_guard  # noqa: E402

KEY_FILE = os.path.join(HERE, "scrape", "fake-key.env")


def fake_key():
    """The stand-in key's two values, read from its file (so that no other tracked file holds them)."""
    with open(KEY_FILE) as fh:
        kv = dict(line.strip().split("=", 1) for line in fh if "=" in line and not line.startswith("#"))
    return [kv[k].strip('"') for k in ss_key.KEYS]


DEV = fake_key()
USER, PASSWORD = "tester", "s3cret-pw&x"
HANG_GUARD = 60  # s: far past any run here (each takes well under a second of work)

# ScreenScraper system IDs (src/scrape/ss_ident.c)
MD, GBA, GB, GBC, PS = 1, 12, 9, 10, 57


def crc(data):
    return f"{zlib.crc32(data) & 0xFFFFFFFF:08X}"


def game(gid, system, data, romnom, **kw):
    g = {"id": gid, "system": system, "crc": crc(data) if data is not None else "", "romnom": romnom,
         "size": len(data) if data is not None else 0, "noms": {"wor": f"Game {gid}"}, "synopsis": {"en": f"About game {gid}."},
         "note": 16, "dates": {"us": "1991-06-23"}, "developer": "Dev & Co", "publisher": "Pub", "players": "1-2",
         "genre": {"en": "Platform"}, "media": [["box-2D", "us"], ["ss", "wor"], ["support-texture", "us"],
                                                ["video-normalized", ""]]}
    g.update(kw)
    return g


class Server:
    """The stand-in, one per test class: its world rewritten by each test."""

    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="pp-fake-ss-")
        self.proc = subprocess.Popen([sys.executable, "-I", FAKE, self.dir], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        port = os.path.join(self.dir, "port")
        deadline = time.monotonic() + HANG_GUARD
        while not os.path.exists(port):
            if self.proc.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("fake server did not start: " + self.proc.stderr.read().decode(errors="replace"))
            time.sleep(0.02)
        with open(port) as fh:
            self.port = int(fh.read())
        self.host = f"127.0.0.1:{self.port}"

    def world(self, **w):
        base = {"dev": DEV, "users": {USER: PASSWORD}, "games": [],
                "quota": {"maxthreads": 1, "maxrequestspermin": 0, "maxrequestsperday": 20000, "requeststoday": 0,
                          "requestskotoday": 0, "maxrequestskoperday": 2000, "maxdownloadspeed": 0}}
        base.update(w)
        with open(os.path.join(self.dir, "world.json.tmp"), "w") as fh:
            json.dump(base, fh)
        os.replace(os.path.join(self.dir, "world.json.tmp"), os.path.join(self.dir, "world.json"))
        open(os.path.join(self.dir, "requests.jsonl"), "w").close()

    def requests(self):
        with open(os.path.join(self.dir, "requests.jsonl")) as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def stop(self):
        self.proc.kill()
        self.proc.wait()
        shutil.rmtree(self.dir, ignore_errors=True)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Server()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pp-scrape-test-")
        self.games = os.path.join(self.tmp, "games")
        self.run = os.path.join(self.tmp, "run")
        self.wifi = os.path.join(self.tmp, "ppwifi")
        self.net = os.path.join(self.tmp, "ppnet")
        for d in (self.games, self.run, self.wifi, self.net):
            os.makedirs(d)
        open(os.path.join(self.wifi, "lease"), "w").close()
        open(os.path.join(self.net, "clock"), "w").close()
        self.server.world()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def env(self, **extra):
        e = {"PATH": "/usr/bin:/bin", "PAPERPLANE_GAMES": self.games, "PP_SCRAPE_RUN": self.run, "PP_PPWIFI_RUN": self.wifi,
             "PP_PPNET_RUN": self.net, "PP_CURL": shutil.which("curl") or "/usr/bin/curl",
             "PP_SS_API": f"https://{self.server.host}/api2/", "PP_SS_CACERT": os.path.join(self.server.dir, "ca.pem"),
             "PP_SS_HOST": self.server.host, "PP_SCRAPE_TEST_PACE_MS": "0", "PP_SCRAPE_TEST_SCALE": "1000",
             "PP_PAPERPLANE_RELEASE": os.path.join(self.tmp, "release"), "ASAN_OPTIONS": "detect_leaks=0"}
        e.update(extra)
        return e

    def rom(self, system, name, data):
        p = os.path.join(self.games, "Roms", system, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(data)
        return p

    def settings(self, **kw):
        s = {"boxart": "on", "screenshot": "off", "label": "on", "video": "off", "rating": "on", "synopsis": "on",
             "overwrite": "off", "region": "auto", "systems": "all"}
        s.update(kw)
        d = os.path.join(self.games, "PaperPlane", "scraper")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "settings.txt"), "w") as fh:
            fh.write("".join(f"{k}={v}\n" for k, v in s.items()))

    def account(self, user=USER, password=PASSWORD):
        d = os.path.join(self.games, "PaperPlane", "accounts")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "screenscraper.txt"), "w") as fh:
            fh.write(f"user={user}\npassword={password}\n")

    def signin(self, user=USER, password=PASSWORD, **env):
        r = subprocess.run([BIN, "signin"], input=f"{user}\n{password}\n", capture_output=True, text=True, env=self.env(**env),
                           timeout=HANG_GUARD)
        return r.returncode, self.kv(os.path.join(self.run, "signin"))

    def start(self, lang="en", **env):
        return subprocess.Popen([BIN, "start", "--lang", lang], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env=self.env(**env))

    def run_to_end(self, lang="en", **env):
        p = self.start(lang, **env)
        out, err = p.communicate(timeout=HANG_GUARD)
        self.assertNotIn("ERROR: AddressSanitizer", err)
        self.assertNotIn("runtime error", err)
        return p.returncode, self.state()

    def kv(self, path):
        try:
            with open(path) as fh:
                return dict(line.rstrip("\n").split("=", 1) for line in fh if "=" in line)
        except FileNotFoundError:
            return {}

    def state(self):
        return self.kv(os.path.join(self.run, "state"))

    def wait_state(self, pred, p=None):
        deadline = time.monotonic() + HANG_GUARD
        while True:
            s = self.state()
            if pred(s):
                return s
            if p is not None and p.poll() is not None:
                self.fail(f"pp-scrape ended ({p.returncode}) before the state was seen: {s}")
            if time.monotonic() > deadline:  # hang guard: the wait has ended long before this
                self.fail(f"state not seen: {s}")
            time.sleep(0.02)

    def gamelist(self, system):
        with open(os.path.join(self.games, "Roms", system, "gamelist.xml"), encoding="utf-8") as fh:
            return fh.read()

    def media(self, system, sub):
        d = os.path.join(self.games, "Roms", system, sub)
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    def calls(self, endpoint):
        return [r for r in self.server.requests() if r["path"].endswith(endpoint)]

    def journal_files(self):
        d = os.path.join(self.games, "PaperPlane", "scraper", "run")
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    def temp_files(self):
        found = []
        for dp, dn, fn in os.walk(self.games):
            found += [os.path.join(dp, n) for n in fn if n.startswith(".pp-tmp-")]
        return found


class TestSignIn(Base):
    def test_right_password_is_saved_and_the_quota_shown(self):
        rc, res = self.signin()
        self.assertEqual(rc, 0)
        self.assertEqual(res["result"], "ok")
        self.assertEqual(res["max"], "20000")
        with open(os.path.join(self.games, "PaperPlane", "accounts", "screenscraper.txt")) as fh:
            self.assertEqual(fh.read(), f"user={USER}\npassword={PASSWORD}\n")
        q = self.calls("ssuserInfos.php")[0]["query"]
        # the key from the build's header, unscrambled; the password sent as typed (URL-encoded on the way)
        self.assertEqual([q["devid"], q["devpassword"], q["ssid"], q["sspassword"]], DEV + [USER, PASSWORD])
        self.assertEqual(q["output"], "json")
        self.assertTrue(q["softname"].startswith("PaperPlane-"), q["softname"])

    def test_softname_has_the_release_version(self):
        with open(os.path.join(self.tmp, "release"), "w") as fh:
            fh.write('NAME=PaperPlane\nVERSION="0.3.1"\n')
        self.signin()
        self.assertEqual(self.calls("ssuserInfos.php")[0]["query"]["softname"], "PaperPlane-0.3.1")

    def test_wrong_password_is_not_saved(self):
        rc, res = self.signin(password="nope")
        self.assertNotEqual(rc, 0)
        self.assertEqual(res["result"], "wrong")
        self.assertFalse(os.path.exists(os.path.join(self.games, "PaperPlane", "accounts", "screenscraper.txt")))

    def test_refused_key_says_unavailable(self):
        self.server.world(dev=["other", "key"])
        self.assertEqual(self.signin()[1]["result"], "unavailable")

    def test_blocked_version(self):
        self.server.world(forced={"*": [{"status": 426, "body": "obsolete"}]})
        self.assertEqual(self.signin()[1]["result"], "update")

    def test_busy_and_down(self):
        self.server.world(forced={"*": [{"status": 401}]})
        self.assertEqual(self.signin()[1]["result"], "busy")
        self.server.world(forced={"*": [{"status": 423}]})
        self.assertEqual(self.signin()[1]["result"], "down")

    def test_no_lease_is_no_connection_and_no_request(self):
        os.remove(os.path.join(self.wifi, "lease"))
        self.assertEqual(self.signin()[1]["result"], "noconn")
        self.assertEqual(self.server.requests(), [])

    def test_clock_before_the_floor(self):
        self.assertEqual(self.signin(PP_SCRAPE_TEST_NOW="1700000000")[1]["result"], "clock")
        self.assertEqual(self.server.requests(), [])

    def test_wrong_ca_is_no_connection(self):
        self.assertEqual(self.signin(PP_SS_CACERT=os.path.join(self.server.dir, "other-ca.pem"))[1]["result"], "noconn")


class TestRun(Base):
    def setUp(self):
        super().setUp()
        self.account()

    def test_found_by_crc_writes_ticked_media_and_texts(self):
        data = b"sonic" * 100
        self.rom("MD", "Sonic (USA).md", data)
        self.server.world(games=[game(3, MD, data, "Sonic (USA).md", synopsis={"en": "Fast <blue> & hedgehog."})])
        self.settings()
        rc, st = self.run_to_end()
        self.assertEqual(rc, 0, st)
        self.assertEqual((st["state"], st["done"], st["total"], st["found"]), ("done", "1", "1", "1"))
        self.assertEqual(self.media("MD", "boxart"), ["Sonic (USA).jpg"])
        self.assertEqual(self.media("MD", "labels"), ["Sonic (USA).png"])
        self.assertEqual(self.media("MD", "screenshots"), [])  # off by default
        self.assertEqual(self.media("MD", "video"), [])
        q = self.calls("jeuInfos.php")[0]["query"]
        self.assertEqual((q["crc"], q["romnom"], q["romtaille"], q["systemeid"]), (crc(data), "Sonic (USA).md", "500", "1"))
        box = [r["query"] for r in self.calls("mediaJeu.php") if r["query"]["media"].startswith("box-2D")][0]
        self.assertEqual((box["maxwidth"], box["maxheight"], box["outputformat"], box["media"]), ("640", "640", "jpg", "box-2D(us)"))
        label = [r["query"] for r in self.calls("mediaJeu.php") if r["query"]["media"].startswith("support-texture")][0]
        self.assertEqual(label["outputformat"], "png")
        xml = self.gamelist("MD")
        self.assertIn('<game id="3" source="ScreenScraper.fr">', xml)
        self.assertIn("<path>./Sonic (USA).md</path>", xml)
        self.assertIn("<name>Game 3</name>", xml)
        self.assertIn("<desc>Fast &lt;blue&gt; &amp; hedgehog.</desc>", xml)
        self.assertIn("<rating>0.80</rating>", xml)
        self.assertIn("<releasedate>19910623T000000</releasedate>", xml)
        self.assertIn("<developer>Dev &amp; Co</developer>", xml)
        self.assertIn("<thumbnail>./boxart/Sonic (USA).jpg</thumbnail>", xml)
        # The menu's info index (src/features/ppinfo.h), written with the gamelist: the game's rating, synopsis and year.
        with open(os.path.join(self.games, "PaperPlane", "Cache", "Info", "MD.ppi"), "rb") as fh:
            ppi = fh.read()
        self.assertEqual(ppi[:8], b"PPINFO2\0")
        self.assertEqual(int.from_bytes(ppi[28:32], "little"), 1)
        self.assertEqual(ppi[40 + 6], 8)  # 0.80: four stars, in half stars
        self.assertEqual(int.from_bytes(ppi[40 + 14:40 + 16], "little"), 1991)  # <releasedate>19910623T000000
        self.assertTrue(ppi.endswith(b"Sonic (USA).mdFast <blue> & hedgehog."))
        self.assertEqual(self.journal_files(), [])  # a finished run leaves no job
        self.assertEqual(self.temp_files(), [])

    def test_nothing_missing_makes_no_request(self):
        data = b"x" * 64
        self.rom("GBA", "Game.gba", data)
        for sub, name in (("boxart", "Game.png"), ("labels", "Game.jpg")):
            self.rom("GBA", f"{sub}/{name}", b"old")
        with open(os.path.join(self.games, "Roms", "GBA", "gamelist.xml"), "w") as fh:
            fh.write('<?xml version="1.0"?>\n<gameList>\n\t<game>\n\t\t<path>./Game.gba</path>\n\t\t<desc>Mine</desc>\n'
                     "\t\t<rating>0.5</rating>\n\t</game>\n</gameList>\n")
        self.server.world(games=[game(5, GBA, data, "Game.gba")])
        self.settings()
        rc, st = self.run_to_end()
        self.assertEqual((st["state"], st["skipped"], st["found"]), ("done", "1", "0"))
        self.assertEqual(self.calls("jeuInfos.php"), [])

    def test_overwrite_replaces_media_and_texts(self):
        data = b"y" * 77
        self.rom("GBA", "Game.gba", data)
        self.rom("GBA", "boxart/Game.png", b"old")  # the index takes .png first: replaced by the new .jpg
        with open(os.path.join(self.games, "Roms", "GBA", "gamelist.xml"), "w") as fh:
            fh.write('<?xml version="1.0"?>\n<gameList>\n\t<game>\n\t\t<path>./Game.gba</path>\n\t\t<desc>Old</desc>\n'
                     "\t\t<favorite>true</favorite>\n\t</game>\n</gameList>\n")
        self.server.world(games=[game(5, GBA, data, "Game.gba", synopsis={"en": "English.", "es": "Español."})])
        self.settings(overwrite="on")
        self.run_to_end(lang="es")
        self.assertEqual(self.media("GBA", "boxart"), ["Game.jpg"])
        xml = self.gamelist("GBA")
        self.assertIn("<desc>Español.</desc>", xml)
        self.assertNotIn("Old", xml)
        self.assertIn("<favorite>true</favorite>", xml)

    def test_language_falls_back_to_english_only(self):
        data = b"z" * 50
        self.rom("GBA", "A.gba", data)
        self.rom("GBA", "B.gba", data + b"1")
        self.server.world(games=[game(1, GBA, data, "A.gba", synopsis={"en": "English A.", "fr": "Français A."}),
                                 game(2, GBA, data + b"1", "B.gba", synopsis={"fr": "Français B."})])
        self.settings()
        self.run_to_end(lang="zh")
        xml = self.gamelist("GBA")
        self.assertIn("<desc>English A.</desc>", xml)
        self.assertNotIn("Français", xml)

    def test_region_from_the_file_name_then_the_setting(self):
        data = b"r" * 40
        media = [["box-2D", "jp"], ["box-2D", "eu"], ["box-2D", "us"]]
        self.rom("MD", "Game (Europe).md", data)
        self.rom("MD", "Other.md", data + b"2")
        self.server.world(games=[game(7, MD, data, "Game (Europe).md", media=media),
                                 game(8, MD, data + b"2", "Other.md", media=media)])
        self.settings(label="off", rating="off", synopsis="off")
        self.run_to_end()
        boxes = sorted(r["query"]["media"] + "/" + r["query"]["jeuid"] for r in self.calls("mediaJeu.php"))
        self.assertEqual(boxes, ["box-2D(eu)/7", "box-2D(us)/8"])  # Auto: the tag, else USA first
        shutil.rmtree(os.path.join(self.games, "Roms", "MD", "boxart"))
        self.server.world(games=[game(7, MD, data, "Game (Europe).md", media=media),
                                 game(8, MD, data + b"2", "Other.md", media=media)])
        self.settings(label="off", rating="off", synopsis="off", region="jp")
        self.run_to_end()
        boxes = sorted(r["query"]["media"] for r in self.calls("mediaJeu.php"))
        self.assertEqual(boxes, ["box-2D(jp)", "box-2D(jp)"])

    def test_screenshot_and_video_in_the_same_pass(self):
        data = b"v" * 30
        self.rom("GBA", "V.gba", data)
        self.server.world(games=[game(9, GBA, data, "V.gba")])
        self.settings(boxart="off", label="off", rating="off", synopsis="off", screenshot="on", video="on")
        self.run_to_end()
        self.assertEqual(self.media("GBA", "screenshots"), ["V.png"])
        self.assertEqual(self.media("GBA", "video"), ["V.mp4"])
        v = [r["query"] for r in self.calls("mediaVideoJeu.php")]
        self.assertEqual([q["media"] for q in v], ["video-normalized"])
        self.assertNotIn("maxwidth", v[0])
        xml = self.gamelist("GBA")
        self.assertIn("<image>./screenshots/V.png</image>", xml)
        self.assertIn("<video>./video/V.mp4</video>", xml)

    def test_video_over_64_mb_is_not_fetched(self):
        data = b"w" * 30
        self.rom("GBA", "W.gba", data)
        self.server.world(games=[game(10, GBA, data, "W.gba", media=[["video", ""]], media_size={"video": 70 << 20})])
        self.settings(boxart="off", label="off", rating="off", synopsis="off", video="on")
        rc, st = self.run_to_end()
        self.assertEqual((st["state"], st["found"]), ("done", "1"))
        self.assertEqual(self.calls("mediaVideoJeu.php"), [])

    def test_not_found_then_search_exact_name_only(self):
        self.rom("MD", "Streets of Rage (USA) [!].md", b"a" * 10)
        self.rom("MD", "Streets (Japan).md", b"b" * 10)
        sor = game(11, MD, b"nomatch", "x.md", noms={"us": "Streets of Rage", "jp": "Bare Knuckle"})
        sor2 = game(12, MD, b"nomatch2", "y.md", noms={"us": "Streets of Rage 2"})
        self.server.world(games=[sor, sor2])
        self.settings(label="off")
        rc, st = self.run_to_end()
        self.assertEqual((st["found"], st["notfound"]), ("1", "1"), st)
        searches = [r["query"]["recherche"] for r in self.calls("jeuRecherche.php")]
        self.assertEqual(sorted(searches), ["Streets", "Streets of Rage"])
        self.assertEqual(self.media("MD", "boxart"), ["Streets of Rage (USA) [!].jpg"])
        with open(os.path.join(self.games, "PaperPlane", "scraper", "not-found.txt")) as fh:
            self.assertEqual(fh.read(), "MD/Streets (Japan).md\n")
        # Overwrite off: the not-found game is not asked again; the found one is complete
        self.server.world(games=[sor, sor2])
        rc, st = self.run_to_end()
        self.assertEqual((st["skipped"], st["notfound"]), ("1", "1"), st)
        self.assertEqual(self.calls("jeuInfos.php") + self.calls("jeuRecherche.php"), [])

    def test_zip_member_crc_then_the_zip_itself(self):
        inner = b"gba-rom" * 50
        p = os.path.join(self.games, "Roms", "GBA")
        os.makedirs(p)
        with zipfile.ZipFile(os.path.join(p, "Packed.zip"), "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("readme.txt", "x")
            z.writestr("folder/Packed (USA).gba", inner)
        with zipfile.ZipFile(os.path.join(p, "Whole.zip"), "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("Whole.gba", b"other" * 30)
        with open(os.path.join(p, "Whole.zip"), "rb") as fh:
            whole = fh.read()
        self.server.world(games=[game(20, GBA, inner, "Packed (USA).gba"), game(21, GBA, whole, "Whole.zip")])
        self.settings(label="off")
        rc, st = self.run_to_end()
        self.assertEqual(st["found"], "2", st)
        q = [r["query"] for r in self.calls("jeuInfos.php")]
        first = [x for x in q if x["romnom"] == "Packed (USA).gba"][0]
        self.assertEqual((first["crc"], first["romtaille"]), (crc(inner), str(len(inner))))
        self.assertEqual([x["romnom"] for x in q if "Whole" in x["romnom"]], ["Whole.gba", "Whole.zip"])
        self.assertEqual(self.media("GBA", "boxart"), ["Packed.jpg", "Whole.jpg"])

    def test_disc_by_name_and_size_with_the_largest_track(self):
        d = os.path.join(self.games, "Roms", "PS")
        os.makedirs(d)
        with open(os.path.join(d, "Disc (USA).cue"), "w") as fh:
            fh.write('FILE "Disc (USA) (Track 1).bin" BINARY\n  TRACK 01 MODE2/2352\nFILE "Disc (USA) (Track 2).bin" BINARY\n')
        with open(os.path.join(d, "Disc (USA) (Track 1).bin"), "wb") as fh:
            fh.write(b"\0" * 5000)
        with open(os.path.join(d, "Disc (USA) (Track 2).bin"), "wb") as fh:
            fh.write(b"\0" * 300)
        self.server.world(games=[game(30, PS, None, "Disc (USA).cue", size=5000)])
        self.settings(label="off")
        rc, st = self.run_to_end()
        self.assertEqual(st["found"], "1", st)
        q = self.calls("jeuInfos.php")[0]["query"]
        self.assertEqual((q["romnom"], q["romtaille"]), ("Disc (USA).cue", "5000"))
        self.assertNotIn("crc", q)

    def test_systems_chosen_only(self):
        self.rom("GBA", "G.gba", b"1" * 9)
        self.rom("MD", "M.md", b"2" * 9)
        self.server.world(games=[game(1, GBA, b"1" * 9, "G.gba"), game(2, MD, b"2" * 9, "M.md")])
        self.settings(systems="MD")
        rc, st = self.run_to_end()
        self.assertEqual((st["total"], st["found"]), ("1", "1"))
        self.assertEqual([r["query"]["systemeid"] for r in self.calls("jeuInfos.php")], ["1"])

    def test_gameid_from_the_cache_on_a_second_run(self):
        data = b"c" * 20
        self.rom("GBA", "C.gba", data)
        self.server.world(games=[game(44, GBA, data, "C.gba")])
        self.settings(label="off")
        self.run_to_end()
        self.server.world(games=[game(44, GBA, data, "C.gba")])
        self.settings(label="off", overwrite="on")
        self.run_to_end()
        self.assertEqual(self.calls("jeuInfos.php")[0]["query"].get("gameid"), "44")


class TestRefusals(Base):
    def setUp(self):
        super().setUp()
        self.account()
        self.data = b"q" * 33
        self.rom("GBA", "Q.gba", self.data)
        self.settings(label="off")

    def world(self, **kw):
        self.server.world(games=[game(1, GBA, self.data, "Q.gba")], **kw)

    def test_busy_waits_then_goes_on(self):
        self.world(forced={"jeuInfos.php": [{"status": 401}, {"status": 401}]})
        rc, st = self.run_to_end()
        self.assertEqual((st["state"], st["found"]), ("done", "1"))
        self.assertEqual(len(self.calls("jeuInfos.php")), 3)

    def test_busy_is_shown_while_it_waits(self):
        self.world(forced={"jeuInfos.php": [{"status": 423}]})
        p = self.start(PP_SCRAPE_TEST_SCALE="1")  # the real 10-minute wait: stopped below
        self.wait_state(lambda s: s.get("reason") == "down", p)
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=HANG_GUARD)
        self.assertEqual(self.state()["state"], "stopped")
        self.assertEqual(self.journal_files(), ["job.txt", "journal.txt"])  # kept: Resume

    def test_too_many_threads_retries(self):
        self.world(forced={"jeuInfos.php": [{"status": 429, "retry_after": 1}]})
        rc, st = self.run_to_end()
        self.assertEqual(st["found"], "1")

    def test_daily_limit_waits_for_paris_midnight(self):
        self.world(forced={"jeuInfos.php": [{"status": 430}]})
        p = self.start(PP_SCRAPE_TEST_SCALE="")  # the real wait (hours): stopped below
        self.wait_state(lambda s: s.get("reason") == "daily", p)
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=HANG_GUARD)
        with open(os.path.join(self.games, "PaperPlane", "logs", "scraper.txt")) as fh:
            self.assertIn("wait reason=daily", fh.read())

    def test_daily_limit_then_goes_on_after_midnight(self):
        self.world(forced={"jeuInfos.php": [{"status": 431}]})  # the tests' wait: a second, not until 00:05 in Paris
        rc, st = self.run_to_end()
        self.assertEqual((st["state"], st["found"]), ("done", "1"))
        self.assertEqual(len(self.calls("jeuInfos.php")), 2)

    def test_quota_used_up_in_a_reply_waits_too(self):
        self.world(quota={"maxthreads": 1, "maxrequestsperday": 3, "requeststoday": 5})
        p = self.start(PP_SCRAPE_TEST_SCALE="")
        s = self.wait_state(lambda s: s.get("reason") == "daily", p)
        self.assertEqual(s["max"], "3")
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=HANG_GUARD)

    def test_wrong_password_stops_the_run(self):
        self.account(password="changed")
        self.world()
        rc, st = self.run_to_end()
        self.assertEqual((st["state"], st["reason"]), ("failed", "login"))
        self.assertEqual(self.journal_files(), ["job.txt", "journal.txt"])

    def test_refused_key_and_blocked_version_stop(self):
        self.world(dev=["x", "y"])
        self.assertEqual(self.run_to_end()[1]["reason"], "unavailable")
        self.world(forced={"*": [{"status": 426}]})
        self.assertEqual(self.run_to_end()[1]["reason"], "update")

    def test_not_signed_in(self):
        os.remove(os.path.join(self.games, "PaperPlane", "accounts", "screenscraper.txt"))
        rc, st = self.run_to_end()
        self.assertEqual((st["state"], st["reason"]), ("failed", "noaccount"))
        self.assertEqual(self.server.requests(), [])

    def test_waits_for_wifi_then_goes_on(self):
        self.world()
        os.remove(os.path.join(self.wifi, "lease"))
        p = self.start()
        self.wait_state(lambda s: s.get("reason") == "wifi", p)
        self.assertEqual(self.server.requests(), [])
        open(os.path.join(self.wifi, "lease"), "w").close()
        p.communicate(timeout=HANG_GUARD)
        self.assertEqual((self.state()["state"], self.state()["found"]), ("done", "1"))

    def test_clock_not_set_waits(self):
        self.world()
        p = self.start(PP_SCRAPE_TEST_NOW="1700000000")
        self.wait_state(lambda s: s.get("reason") == "clock", p)
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=HANG_GUARD)
        self.assertEqual(self.server.requests(), [])

    def test_lost_connection_retries(self):
        self.world(forced={"jeuInfos.php": [{"status": 503}]})
        rc, st = self.run_to_end()
        self.assertEqual(st["found"], "1")

    def test_card_full_stops_keeping_the_job(self):
        self.world()
        rc, st = self.run_to_end(PP_SCRAPE_TEST_FREE=str(100 << 20))
        self.assertEqual((st["state"], st["reason"]), ("failed", "full"))
        self.assertEqual(self.media("GBA", "boxart"), [])
        self.assertEqual(self.journal_files(), ["job.txt", "journal.txt"])


class TestResume(Base):
    """A run cut off anywhere (a power cut, a kill) goes on where it was, without partial or duplicate files."""

    def setUp(self):
        super().setUp()
        self.account()
        self.games_data = [(f"G{i}.gba", bytes([65 + i]) * (40 + i)) for i in range(4)]
        for name, data in self.games_data:
            self.rom("GBA", name, data)
        self.settings()

    def world(self):
        self.server.world(games=[game(100 + i, GBA, d, n) for i, (n, d) in enumerate(self.games_data)])

    def check_complete(self):
        self.assertEqual(self.media("GBA", "boxart"), [f"G{i}.jpg" for i in range(4)])
        self.assertEqual(self.media("GBA", "labels"), [f"G{i}.png" for i in range(4)])
        xml = self.gamelist("GBA")
        for i in range(4):
            self.assertEqual(xml.count(f"<path>./G{i}.gba</path>"), 1, xml)
        self.assertEqual(self.temp_files(), [])
        self.assertEqual(self.journal_files(), [])

    def test_cut_at_every_step_then_resume(self):
        for step in ("tmp:1", "tmp:3", "media:2", "journal:1", "journal:3", "gamelist:1"):
            with self.subTest(step=step):
                for sub in ("boxart", "labels"):
                    shutil.rmtree(os.path.join(self.games, "Roms", "GBA", sub), ignore_errors=True)
                for f in ("gamelist.xml",):
                    p = os.path.join(self.games, "Roms", "GBA", f)
                    if os.path.exists(p):
                        os.remove(p)
                shutil.rmtree(os.path.join(self.games, "PaperPlane", "scraper", "cache"), ignore_errors=True)
                self.world()
                p = self.start(PP_SCRAPE_TEST_DIE=step)
                p.communicate(timeout=HANG_GUARD)
                self.assertEqual(p.returncode, 9)
                self.assertEqual(self.journal_files(), ["job.txt", "journal.txt"])
                rc, st = self.run_to_end()
                self.assertEqual((rc, st["state"], st["done"], st["total"]), (0, "done", "4", "4"), st)
                self.check_complete()
                # no picture fetched twice but the one cut off before its rename (a game found since the gamelist's
                # last write is looked up again for its texts; its pictures are there)
                media = [r["query"]["media"] + r["query"]["jeuid"] for r in self.calls("mediaJeu.php")]
                self.assertLessEqual(len(media), 8 + 1, media)

    def test_stop_drops_the_job_and_term_keeps_it(self):
        self.server.world(games=[game(100 + i, GBA, d, n) for i, (n, d) in enumerate(self.games_data)], slow_ms=300)
        p = self.start()
        self.wait_state(lambda s: s.get("state") == "running", p)
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=HANG_GUARD)
        self.assertEqual(self.state()["state"], "stopped")
        self.assertEqual(self.journal_files(), ["job.txt", "journal.txt"])
        p = self.start()
        self.wait_state(lambda s: s.get("state") == "running", p)
        p.send_signal(signal.SIGUSR1)
        p.communicate(timeout=HANG_GUARD)
        self.assertEqual(self.state()["state"], "stopped")
        self.assertEqual(self.journal_files(), [])
        self.assertEqual(self.temp_files(), [])

    def test_held_and_continued(self):
        """The menu's hold: SIGSTOP to the run's process group for a game or a sleep, SIGCONT after."""
        self.server.world(games=[game(100 + i, GBA, d, n) for i, (n, d) in enumerate(self.games_data)], slow_ms=100)
        p = self.start()
        s = self.wait_state(lambda s: s.get("state") == "running" and int(s.get("done", 0)) >= 1, p)
        pgid = int(s["pid"])
        self.assertEqual(os.getpgid(p.pid), pgid)  # a group of its own
        os.killpg(pgid, signal.SIGSTOP)
        os.killpg(pgid, signal.SIGCONT)
        p.communicate(timeout=HANG_GUARD)
        self.assertEqual(self.state()["state"], "done")
        self.check_complete()

    def test_one_run_at_a_time(self):
        self.server.world(games=[game(100 + i, GBA, d, n) for i, (n, d) in enumerate(self.games_data)], slow_ms=200)
        p = self.start()
        self.wait_state(lambda s: s.get("state") == "running", p)
        q = self.start()
        q.communicate(timeout=HANG_GUARD)
        self.assertEqual(q.returncode, 2)
        p.communicate(timeout=HANG_GUARD)
        self.check_complete()


class TestSecrets(Base):
    def test_passwords_never_in_a_command_line_log_or_state(self):
        self.account()
        data = b"s" * 20
        self.rom("GBA", "S.gba", data)
        self.server.world(games=[game(1, GBA, data, "S.gba")], slow_ms=400)
        self.settings()
        p = self.start()
        seen = []
        while p.poll() is None:  # every process's command line while the run's curl requests are under way
            ps = subprocess.run(["ps", "-axww", "-o", "command"], capture_output=True, text=True).stdout
            seen.append(ps)
            time.sleep(0.05)
        p.communicate(timeout=HANG_GUARD)
        self.assertTrue(any("curl -q -K -" in s for s in seen), "no curl seen")
        for s in seen:
            for secret in (PASSWORD, DEV[1]):
                self.assertNotIn(secret, s)
        texts = []
        for d in (self.run, os.path.join(self.games, "PaperPlane", "logs"), os.path.join(self.games, "PaperPlane", "scraper"),
                  os.path.join(self.games, "Roms")):
            for dp, dn, fn in os.walk(d):
                for n in fn:
                    with open(os.path.join(dp, n), "rb") as fh:
                        texts.append((n, fh.read()))
        self.assertTrue(texts)
        for n, t in texts:
            for secret in (PASSWORD, DEV[0], DEV[1], USER):
                self.assertNotIn(secret.encode(), t, n)

    def test_build_without_a_key(self):
        self.assertEqual(subprocess.run([NOKEY_BIN, "--has-key"]).returncode, 3)
        self.assertEqual(subprocess.run([BIN, "--has-key"]).returncode, 0)
        self.account()
        r = subprocess.run([NOKEY_BIN, "start"], env=self.env(), capture_output=True, timeout=HANG_GUARD)
        self.assertEqual(r.returncode, 3)
        self.assertEqual(self.state()["reason"], "nokey")
        self.assertEqual(self.server.requests(), [])

    def test_key_header_scrambles_and_refuses_an_open_file(self):
        tmp = os.path.join(self.tmp, "key.env")
        with open(tmp, "w") as fh:
            fh.write("PP_SS_DEVID=abcdefgh\nPP_SS_DEVPASSWORD='pw-123456'\n")
        os.chmod(tmp, 0o644)
        out = os.path.join(self.tmp, "ss_key.h")
        env = dict(os.environ, PP_SS_ENV=tmp)
        r = subprocess.run([sys.executable, "-I", "scripts/ss_key.py", "header", out], cwd=ROOT, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("chmod 600", r.stderr)
        self.assertFalse(os.path.exists(out))
        os.chmod(tmp, 0o600)
        r = subprocess.run([sys.executable, "-I", "scripts/ss_key.py", "header", out], cwd=ROOT, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        for stream in (r.stdout, r.stderr):
            self.assertNotIn("abcdefgh", stream)
            self.assertNotIn("pw-123456", stream)
        with open(out) as fh:
            h = fh.read()
        self.assertIn("#define PP_SS_HAS_KEY 1", h)
        self.assertNotIn("abcdefgh", h)
        self.assertEqual(os.stat(out).st_mode & 0o777, 0o600)
        # The same key gives the same header (repeatable builds), another key another pad.
        subprocess.run([sys.executable, "-I", "scripts/ss_key.py", "header", out], cwd=ROOT, env=env, check=True,
                       capture_output=True)
        with open(out) as fh:
            self.assertEqual(fh.read(), h)
        with open(tmp, "w") as fh:
            fh.write("PP_SS_DEVID=abcdefgi\nPP_SS_DEVPASSWORD='pw-123456'\n")
        subprocess.run([sys.executable, "-I", "scripts/ss_key.py", "header", out], cwd=ROOT, env=env, check=True,
                       capture_output=True)
        with open(out) as fh:
            other = fh.read()
        pad = lambda text: text.split("ss_key_pad")[1].split("};")[0]  # noqa: E731
        self.assertNotEqual(pad(other), pad(h))
        state = subprocess.run([sys.executable, "-I", "scripts/ss_key.py", "state"], cwd=ROOT, env=env, capture_output=True,
                               text=True).stdout
        self.assertTrue(state.startswith("present size="), state)
        self.assertNotIn("abcdefgh", state)
        env["PP_SS_ENV"] = os.path.join(self.tmp, "none.env")
        self.assertEqual(subprocess.run([sys.executable, "-I", "scripts/ss_key.py", "state"], cwd=ROOT, env=env,
                                        capture_output=True, text=True).stdout.strip(), "absent")


class TestKeyGuard(unittest.TestCase):
    """The developer key is in no file git tracks, in this repository or PaperPlane's (scripts/ss_key_guard.py, also
    the pre-push check). The stand-in key is only in its own file."""

    def test_no_key_in_tracked_files(self):
        base = os.environ.get("PAPERPLANE_BASE") or os.path.join(os.path.dirname(ROOT), "paperplane")
        repos = [ROOT] + ([base] if os.path.isdir(os.path.join(base, ".git")) or os.path.isfile(os.path.join(base, ".git")) else [])
        found = ss_key_guard.scan(repos, ss_key_guard.values() + DEV, allow={KEY_FILE})
        self.assertEqual(found, [])
        # the guard itself finds a value where it is
        found = ss_key_guard.scan([ROOT], DEV[1:])
        self.assertEqual([os.path.relpath(f, ROOT) for f in found], ["tests/scrape/fake-key.env"])



class LibretroServer:
    """Offline HTTPS server mocking raw.githubusercontent.com/libretro-thumbnails and api.github.com."""

    def __init__(self, cert_pem, key_pem):
        import http.server
        import ssl
        import threading
        self.routes = {}
        self.seq = {}
        self.requests = []
        self.lock = threading.Lock()
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                from urllib.parse import unquote
                path = unquote(self.path.split("?", 1)[0])
                with parent.lock:
                    parent.requests.append(path)
                    sq = parent.seq.get(path)
                    if sq:
                        resp = sq.pop(0) if len(sq) > 1 else sq[0]
                    else:
                        resp = parent.routes.get(path)
                if resp is None:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return
                code, ctype, body = resp
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(certfile=cert_pem, keyfile=key_pem)
        self.httpd.socket = ctx.wrap_socket(self.httpd.socket, server_side=True)
        self.port = self.httpd.server_address[1]
        self.host = f"127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def clear(self):
        with self.lock:
            self.routes.clear()
            self.seq.clear()
            self.requests.clear()

    def set_seq(self, path, items):
        with self.lock:
            self.seq[path] = [(code, ctype, body.encode() if isinstance(body, str) else body) for code, ctype, body in items]

    def set_json(self, path, obj):
        body = json.dumps(obj).encode()
        with self.lock:
            self.routes[path] = (200, "application/json", body)

    def set_html(self, path, html):
        body = html.encode()
        with self.lock:
            self.routes[path] = (200, "text/html", body)

    def set_code(self, path, code):
        with self.lock:
            self.routes[path] = (code, "text/plain", b"")

    def set_png(self, path, data):
        with self.lock:
            self.routes[path] = (200, "image/png", data)

    def reqs(self):
        with self.lock:
            return list(self.requests)

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def pathlib_read(path):
    with open(path, "rb") as fh:
        return fh.read()


PNG_A = b"\x89PNG\r\n\x1a\n" + b"A" * 32
PNG_B = b"\x89PNG\r\n\x1a\n" + b"B" * 32


class TestLibretro(Base):
    """Keyless cover-art scraping via Libretro Thumbnails (raw CDN + cached non-recursive GitHub Trees API)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cert = os.path.join(cls.server.dir, "server.pem")
        key = os.path.join(cls.server.dir, "server.key")
        cls.lr = LibretroServer(cert, key)

    @classmethod
    def tearDownClass(cls):
        cls.lr.stop()
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        self.lr.clear()

    def lr_env(self):
        e = self.env()
        e["PP_SS_HOST"] = self.lr.host
        e["PP_SCRAPE_LR_URL"] = f"https://{self.lr.host}/raw"
        e["PP_SCRAPE_LR_API"] = f"https://{self.lr.host}/api"
        e["PP_SCRAPE_LR_IDX"] = f"https://{self.lr.host}/idx"
        e["PP_SCRAPE_TEST_PACE_MS"] = "1"
        return e

    def run_lr(self, bin_path=NOKEY_BIN):
        return subprocess.run([bin_path, "start", "--source", "libretro", "--lang", "en"],
                              env=self.lr_env(), capture_output=True, text=True, timeout=HANG_GUARD)

    def test_keyless_direct_download_and_overwrite(self):
        self.assertEqual(subprocess.run([NOKEY_BIN, "--has-libretro"]).returncode, 0)
        self.assertEqual(subprocess.run([BIN, "--has-libretro"]).returncode, 0)
        self.rom("GBA", "Chrono Quest (USA).gba", b"x" * 64)
        self.settings(boxart="on", screenshot="on", overwrite="off", region="us", systems="GBA")
        self.lr.set_png("/raw/Nintendo_-_Game_Boy_Advance/master/Named_Boxarts/Chrono Quest (USA).png", PNG_A)
        self.lr.set_png("/raw/Nintendo_-_Game_Boy_Advance/master/Named_Snaps/Chrono Quest (USA).png", PNG_B)
        r = self.run_lr()
        self.assertEqual(r.returncode, 0, r.stderr)
        st = self.state()
        self.assertEqual((st["state"], st["found"], st["failed"]), ("done", "1", "0"))
        box = os.path.join(self.games, "Roms", "GBA", "boxart", "Chrono Quest (USA).png")
        snap = os.path.join(self.games, "Roms", "GBA", "screenshots", "Chrono Quest (USA).png")
        self.assertEqual(pathlib_read(box), PNG_A)
        self.assertEqual(pathlib_read(snap), PNG_B)
        # No GitHub API call needed on direct CDN hit
        self.assertFalse(any(p.startswith("/api/") for p in self.lr.reqs()))
        # Re-run with overwrite=off skips existing media
        self.lr.clear()
        self.lr.set_png("/raw/Nintendo_-_Game_Boy_Advance/master/Named_Boxarts/Chrono Quest (USA).png", PNG_B)
        r = self.run_lr()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["skipped"], "1")
        self.assertEqual(pathlib_read(box), PNG_A)
        # Re-run with overwrite=on replaces existing media
        self.settings(boxart="on", screenshot="off", overwrite="on", region="us", systems="GBA")
        r = self.run_lr()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["found"], "1")
        self.assertEqual(pathlib_read(box), PNG_B)

    def test_sanitization_and_arcade_gamelist_title(self):
        self.rom("ARCADE", "mslugx.zip", b"z" * 32)
        gl = os.path.join(self.games, "Roms", "ARCADE", "gamelist.xml")
        os.makedirs(os.path.dirname(gl), exist_ok=True)
        with open(gl, "w") as fh:
            fh.write('<?xml version="1.0"?>\n<gameList><game><path>./mslugx.zip</path>'
                     '<name>Metal &amp; Slug: X / Special</name></game></gameList>\n')
        self.settings(boxart="on", screenshot="off", overwrite="off", region="us", systems="ARCADE")
        # & : / sanitized to _
        self.lr.set_png("/raw/MAME/master/Named_Boxarts/Metal _ Slug_ X _ Special.png", PNG_A)
        r = self.run_lr()
        self.assertEqual(r.returncode, 0, r.stderr)
        st = self.state()
        self.assertEqual((st["state"], st["found"], st["failed"]), ("done", "1", "0"))
        box = os.path.join(self.games, "Roms", "ARCADE", "boxart", "mslugx.png")
        self.assertEqual(pathlib_read(box), PNG_A)

    def test_tree_api_fallback_region_pick_and_cache_reuse(self):
        self.rom("GBA", "Star Runner.gba", b"1" * 32)
        self.rom("GBA", "Wave Rider.gba", b"2" * 32)
        self.settings(boxart="on", screenshot="off", overwrite="off", region="us", systems="GBA")
        # Root tree + Named_Boxarts subtree
        self.lr.set_json("/api/Nintendo_-_Game_Boy_Advance/git/trees/master", {
            "tree": [{"path": "Named_Boxarts", "sha": "abc123box"}],
            "truncated": False,
        })
        self.lr.set_json("/api/Nintendo_-_Game_Boy_Advance/git/trees/abc123box", {
            "tree": [
                {"path": "Star Runner (Europe).png"},
                {"path": "Star Runner (USA).png"},
                {"path": "Wave Rider (Europe).png"},
            ],
            "truncated": False,
        })
        self.lr.set_png("/raw/Nintendo_-_Game_Boy_Advance/master/Named_Boxarts/Star Runner (USA).png", PNG_A)
        self.lr.set_png("/raw/Nintendo_-_Game_Boy_Advance/master/Named_Boxarts/Wave Rider (Europe).png", PNG_B)
        r = self.run_lr()
        self.assertEqual(r.returncode, 0, r.stderr)
        st = self.state()
        self.assertEqual((st["state"], st["found"], st["failed"]), ("done", "2", "0"))
        self.assertEqual(pathlib_read(os.path.join(self.games, "Roms", "GBA", "boxart", "Star Runner.png")), PNG_A)
        self.assertEqual(pathlib_read(os.path.join(self.games, "Roms", "GBA", "boxart", "Wave Rider.png")), PNG_B)
        # Exactly 2 API calls total (root + subtree), reused across both games
        api_calls = [p for p in self.lr.reqs() if p.startswith("/api/")]
        self.assertEqual(api_calls, [
            "/api/Nintendo_-_Game_Boy_Advance/git/trees/master",
            "/api/Nintendo_-_Game_Boy_Advance/git/trees/abc123box",
        ])
        idx_file = os.path.join(self.games, "PaperPlane", "scraper", "cache", "lr-Nintendo_-_Game_Boy_Advance-box.idx")
        self.assertTrue(os.path.exists(idx_file))
        # Third game on a new run reuses cached .idx with ZERO API calls
        self.lr.clear()
        self.rom("GBA", "Star Runner (Alt).gba", b"3" * 32)
        self.lr.set_png("/raw/Nintendo_-_Game_Boy_Advance/master/Named_Boxarts/Star Runner (USA).png", PNG_A)
        r = self.run_lr()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([p for p in self.lr.reqs() if p.startswith("/api/")], [])

    def test_html_index_primary_dot_titles_and_both_images(self):
        """Primary thumbnails.libretro.com HTML index avoids GitHub API 403, preserves dots, and scrapes boxart+screenshot."""
        self.rom("PSP", "Killzone - Liberation (USA).cso", b"1" * 32)
        self.rom("PSP", "FIFA Soccer '14 (USA).cso", b"2" * 32)
        self.rom("PSP", "Super Mario Bros. 3 (USA).cso", b"3" * 32)
        self.settings(boxart="on", screenshot="on", overwrite="off", region="us", systems="PSP")
        # GitHub API returns 403 (rate-limited), but HTML index succeeds
        self.lr.set_code("/api/Sony_-_PlayStation_Portable/git/trees/master", 403)
        html = (
            '<html><body><pre><a href="../">../</a>\n'
            '<a href="Killzone%20-%20Liberation%20%28USA%29%20%28En%2CFr%29.png">Killzone</a>\n'
            '<a href="FIFA%2014%20%28Germany%29.png">FIFA 14</a>\n'
            '<a href="Super%20Mario%20Bros.%203%20%28USA%29.png">SMB3</a>\n'
            '</pre></body></html>'
        )
        self.lr.set_html("/idx/Sony - PlayStation Portable/Named_Boxarts/", html)
        self.lr.set_html("/idx/Sony - PlayStation Portable/Named_Snaps/", html)
        for kind, data in (("Named_Boxarts", PNG_A), ("Named_Snaps", PNG_B)):
            self.lr.set_png(f"/raw/Sony_-_PlayStation_Portable/master/{kind}/Killzone - Liberation (USA) (En,Fr).png", data)
            self.lr.set_png(f"/raw/Sony_-_PlayStation_Portable/master/{kind}/FIFA 14 (Germany).png", data)
            self.lr.set_png(f"/raw/Sony_-_PlayStation_Portable/master/{kind}/Super Mario Bros. 3 (USA).png", data)
        r = self.run_lr()
        self.assertEqual(r.returncode, 0, r.stderr)
        st = self.state()
        self.assertEqual((st["state"], st["found"], st["notfound"], st["failed"]), ("done", "3", "0", "0"))
        for stem in ("Killzone - Liberation (USA)", "FIFA Soccer '14 (USA)", "Super Mario Bros. 3 (USA)"):
            self.assertEqual(pathlib_read(os.path.join(self.games, "Roms", "PSP", "boxart", stem + ".png")), PNG_A)
            self.assertEqual(pathlib_read(os.path.join(self.games, "Roms", "PSP", "screenshots", stem + ".png")), PNG_B)
        self.assertFalse(any(p.startswith("/api/") for p in self.lr.reqs()))

    def test_html_entities_single_quotes_dot_slash_and_token_dedup(self):
        """HTML href decoding handles entities, single quotes, and ./ prefix; duplicate query tokens do not double-count."""
        self.rom("PSP", "Dr. Mario (USA).cso", b"1" * 32)
        self.rom("PSP", "Chip & Dale's Rescue (USA).cso", b"2" * 32)
        self.rom("PSP", "Alpha Alpha (USA).cso", b"3" * 32)
        self.settings(boxart="on", screenshot="off", overwrite="off", region="us", systems="PSP")
        html = (
            "<html><body><pre>"
            "<a href='./Dr.%20Mario%20%28USA%29%20%28En%29.png'>Dr</a>\n"
            "<a href=\"Chip%20&amp;%20Dale&#39;s%20Rescue%20%28USA%29%20%28En%29.png\">CD</a>\n"
            "<a href=\"Alpha%20Beta%20%28USA%29.png\">AB</a>\n"
            "</pre></body></html>"
        )
        self.lr.set_html("/idx/Sony - PlayStation Portable/Named_Boxarts/", html)
        self.lr.set_code("/api/Sony_-_PlayStation_Portable/git/trees/master", 403)
        self.lr.set_png("/raw/Sony_-_PlayStation_Portable/master/Named_Boxarts/Dr. Mario (USA) (En).png", PNG_A)
        self.lr.set_png("/raw/Sony_-_PlayStation_Portable/master/Named_Boxarts/Chip _ Dale's Rescue (USA) (En).png", PNG_B)
        self.lr.set_png("/raw/Sony_-_PlayStation_Portable/master/Named_Boxarts/Alpha Beta (USA).png", PNG_A)
        r = self.run_lr()
        self.assertEqual(r.returncode, 0, r.stderr)
        st = self.state()
        self.assertEqual((st["state"], st["found"], st["notfound"], st["failed"]), ("done", "2", "1", "0"))
        self.assertEqual(pathlib_read(os.path.join(self.games, "Roms", "PSP", "boxart", "Dr. Mario (USA).png")), PNG_A)
        self.assertEqual(pathlib_read(os.path.join(self.games, "Roms", "PSP", "boxart", "Chip & Dale's Rescue (USA).png")), PNG_B)
        self.assertFalse(os.path.exists(os.path.join(self.games, "Roms", "PSP", "boxart", "Alpha Alpha (USA).png")))

    def test_transient_idx_503_retries_and_recovers(self):
        """Transient 503 on HTML index retries via refused() backoff and recovers cleanly on 200."""
        self.rom("PSP", "Wave Hero (USA).cso", b"4" * 32)
        self.settings(boxart="on", screenshot="off", overwrite="off", region="us", systems="PSP")
        html = '<a href="Wave%20Hero%20%28USA%29%20%28En%29.png">WH</a>\n'
        self.lr.set_seq("/idx/Sony - PlayStation Portable/Named_Boxarts/", [
            (503, "text/plain", b""),
            (200, "text/html", html),
        ])
        self.lr.set_code("/api/Sony_-_PlayStation_Portable/git/trees/master", 503)
        self.lr.set_png("/raw/Sony_-_PlayStation_Portable/master/Named_Boxarts/Wave Hero (USA) (En).png", PNG_A)
        r = self.run_lr()
        self.assertEqual(r.returncode, 0, r.stderr)
        st = self.state()
        self.assertEqual((st["state"], st["found"], st["notfound"], st["failed"]), ("done", "1", "0", "0"))
        self.assertEqual(pathlib_read(os.path.join(self.games, "Roms", "PSP", "boxart", "Wave Hero (USA).png")), PNG_A)

    def test_exhausted_idx_503_marks_failed_not_notfound(self):
        """Exhausted 503 on HTML index with API 403 records failed ('E') rather than false notfound ('N')."""
        self.rom("PSP", "Storm Runner (USA).cso", b"5" * 32)
        self.settings(boxart="on", screenshot="off", overwrite="off", region="us", systems="PSP")
        self.lr.set_code("/idx/Sony - PlayStation Portable/Named_Boxarts/", 503)
        self.lr.set_code("/api/Sony_-_PlayStation_Portable/git/trees/master", 403)
        r = self.run_lr()
        self.assertEqual(r.returncode, 0, r.stderr)
        st = self.state()
        self.assertEqual((st["state"], st["found"], st["notfound"], st["failed"]), ("done", "0", "0", "1"))
        nf = os.path.join(self.games, "PaperPlane", "scraper", "not-found.txt")
        self.assertFalse(os.path.exists(nf) and "Storm Runner" in pathlib_read(nf).decode(errors="replace"))

if __name__ == "__main__":
    unittest.main(verbosity=1)
