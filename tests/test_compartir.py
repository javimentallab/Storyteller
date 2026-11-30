# -*- coding: utf-8 -*-
"""Compartir un libro por mensaje: el paquete .storyteller (docs/share-format.md), de ida y vuelta.

Con audio de verdad hecho con ffmpeg (MP3 como el escritorio, M4A/AAC como el móvil) y una biblioteca falsa en
una carpeta temporal. tests/data/movil.storyteller lo escribió el código del móvil (Package.kt, su test
PackageTest.writesSampleForDesktop) y tests/data/escritorio.storyteller este código: el móvil lee ese en sus
pruebas, así que los dos lados se prueban con lo que escribe el otro.

    python -m unittest tests.test_compartir -v
"""
import importlib.util, json, os, shutil, subprocess, sys, tempfile, unittest, wave, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(__file__).resolve().parent / "data"
sys.path.insert(0, str(ROOT))
import st_core as C
import st_share as P

FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
QT = importlib.util.find_spec("PySide6") is not None
NOWIN = 0x08000000 if os.name == "nt" else 0


def tmpdir(test):
    d = Path(tempfile.mkdtemp())
    test.addCleanup(shutil.rmtree, d, True)
    return d


def tone(path, seconds=1.0, freq=440):
    """Audio de verdad: MP3 de 128k como el escritorio o AAC en .m4a como el móvil, según la extensión."""
    codec = {".mp3": ["-codec:a", "libmp3lame", "-b:a", "128k"], ".m4a": ["-codec:a", "aac", "-b:a", "64k"],
             ".wav": ["-codec:a", "pcm_s16le"]}[Path(path).suffix]
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}",
                    "-ac", "1", "-ar", "24000"] + codec + [str(path)], check=True, creationflags=NOWIN)


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,bit_rate:format=duration",
                        "-of", "json", str(path)], capture_output=True, text=True, check=True, creationflags=NOWIN)
    j = json.loads(r.stdout)
    return j["streams"][0]["codec_name"], int(j["streams"][0].get("bit_rate") or 0), float(j["format"]["duration"])


def make_epub(path):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip")
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" '
                   'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile '
                   'full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("OEBPS/content.opf", '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" '
                   'version="3.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Leyendas</dc:title>'
                   '</metadata><manifest><item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/></manifest>'
                   '<spine><itemref idref="c1"/></spine></package>')
        z.writestr("OEBPS/c1.xhtml", "<html><body><p>Había una vez un rey. Tenía tres hijas.</p></body></html>")


def cues(n, step=1.0, title="Capítulo"):
    return {"title": title, "duration": n * step,
            "cues": [{"i": i, "start": i * step, "end": (i + 1) * step, "text": f"Frase {i + 1}."} for i in range(n)]}


def desktop_book(books, name="leyendas", title="Leyendas", partial=True):
    """Un libro como lo deja el escritorio: dos capítulos terminados en MP3 y uno a medias en WAV."""
    d = books / name
    d.mkdir(parents=True)
    make_epub(d / "source.epub")
    (d / "title.txt").write_text(title, "utf-8")
    index = []
    for i in (1, 2):
        tone(d / f"cap0{i}.mp3", 1.0, 300 + 100 * i)
        (d / f"cap0{i}.json").write_text(json.dumps(cues(2, 0.5, f"Cap {i}")), "utf-8")
        index.append({"id": i, "base": f"cap0{i}", "title": f"Cap {i}", "n": 2, "duration": 1.0, "done": True,
                      "sr": 24000, "frames": 0})
    total = 2
    if partial:
        tone(d / "cap03.wav", 2.0, 600)                    # 48000 muestras; el índice da por buenas 24000
        tone(d / "cap03.mp3", 1.0, 600)
        (d / "cap03.json").write_text(json.dumps(cues(3, 0.5, "Cap 3")), "utf-8")
        index.append({"id": 3, "base": "cap03", "title": "Cap 3", "n": 2, "duration": 1.0, "done": False,
                      "sr": 24000, "frames": 24000})
        total = 4
    (d / "manifest.json").write_text(json.dumps(index), "utf-8")
    (d / "gen_state.json").write_text(json.dumps({"total": total, "complete": not partial}), "utf-8")
    (d / "playback.json").write_text(json.dumps({"cap": 1, "base": "cap02", "pos": 700}), "utf-8")
    return d


def mobile_like_package(path, workdir, kind="narrate", version=1, extra=None):
    """Un paquete como lo escribe el móvil (Package.kt): audio AAC en .m4a, un capítulo a medias en WAV."""
    workdir.mkdir(parents=True, exist_ok=True)
    m4a = workdir / "a.m4a"; tone(m4a, 1.0, 500)
    wav = workdir / "b.wav"; tone(wav, 1.0, 700)
    epub = workdir / "source.epub"; make_epub(epub)
    if kind == "import":
        chapters = [{"id": 1, "base": "cap01", "title": "Audio", "n": 2, "duration": 1.0, "done": False,
                     "audio": "cap01.m4a", "cues": "cap01.json"}]
    else:
        chapters = [{"id": 1, "base": "cap01", "title": "Uno", "n": 2, "duration": 1.0, "done": True,
                     "audio": "cap01.m4a", "cues": "cap01.json"},
                    {"id": 2, "base": "cap02", "title": "Dos", "n": 1, "duration": 0.5, "done": False,
                     "audio": "cap02.wav", "cues": "cap02.json", "sr": 24000, "frames": 12000}]
    m = {"format": "storyteller", "version": version, "app": "Storyteller Mobile 1.1.4", "created": "2026-11-30T10:00:00Z",
         "title": "Del móvil", "kind": kind, "language": "es", "complete": False, "total": 5,
         "epub": None if kind == "import" else "source.epub", "chapters": chapters,
         "position": {"base": "cap01", "pos": 400}}
    if kind == "import":
        m.update(covered=0.5, dur=1.0)
    m.update(extra or {})
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("manifest.json", json.dumps(m, ensure_ascii=False))
        if m.get("epub"):
            z.write(epub, "source.epub")
        z.write(m4a, "cap01.m4a")
        z.writestr("cap01.json", json.dumps(cues(2, 0.5, "Uno")))
        if kind != "import":
            z.write(wav, "cap02.wav")
            z.writestr("cap02.json", json.dumps(cues(1, 0.5, "Dos")))
    return m


def library_entry(books, folder):
    """Lo que la biblioteca de la app enseñaría del libro (list_books, sin Qt)."""
    man = json.loads((folder / "manifest.json").read_text("utf-8"))
    return {"n": len(man), "resumable": C.book_resumable(folder), "title": (folder / "title.txt").read_text("utf-8")}


@unittest.skipUnless(FFMPEG, "hace falta ffmpeg")
class DelEscritorio(unittest.TestCase):
    def test_ida_y_vuelta_en_el_escritorio(self):
        home = tmpdir(self)
        src = desktop_book(home / "a" / "books")
        out = home / "Leyendas.storyteller"
        seen = []
        m = P.write_package(src, out, "Storyteller 1.3.3", progress=lambda d, t: seen.append((d, t)))
        self.assertTrue(out.exists())
        self.assertFalse(out.with_name(out.name + ".part").exists())
        self.assertEqual(seen[-1][0], seen[-1][1])          # la barra llega al final
        with zipfile.ZipFile(out) as z:
            names = sorted(z.namelist())
            self.assertEqual(names, ["cap01.json", "cap01.mp3", "cap02.json", "cap02.mp3", "cap03.json",
                                     "cap03.wav", "manifest.json", "source.epub"])
            self.assertEqual(z.getinfo("cap01.mp3").compress_type, zipfile.ZIP_STORED)
            part = json.loads(z.read("cap03.json"))
            self.assertEqual(len(part["cues"]), 2)            # sin audio detrás, la tercera frase no va
            with z.open("cap03.wav") as f:
                tmpwav = home / "c3.wav"; tmpwav.write_bytes(f.read())
        with wave.open(str(tmpwav)) as w:
            self.assertEqual(w.getnframes(), 24000)           # recortado a lo que el índice da por bueno
        self.assertEqual(m["format"], "storyteller")
        self.assertEqual(m["version"], 1)
        self.assertEqual(m["position"], {"base": "cap02", "pos": 700})
        self.assertEqual([c["done"] for c in m["chapters"]], [True, True, False])
        self.assertEqual(m["chapters"][2]["frames"], 24000)

        books = home / "b" / "books"
        dest = P.install_package(out, books)
        self.assertEqual(dest, books / "leyendas")
        self.assertEqual(library_entry(books, dest), {"n": 3, "resumable": True, "title": "Leyendas"})
        man = json.loads((dest / "manifest.json").read_text("utf-8"))
        self.assertEqual(man[2]["frames"], 24000)
        self.assertEqual(man[2]["sr"], 24000)
        self.assertTrue((dest / "cap03.wav").exists() and (dest / "cap03.mp3").exists())
        self.assertEqual(probe(dest / "cap01.mp3")[0], "mp3")
        self.assertEqual((dest / "cap01.mp3").read_bytes(), (src / "cap01.mp3").read_bytes())   # MP3: tal cual
        self.assertEqual(json.loads((dest / "playback.json").read_text("utf-8")),
                         {"cap": 1, "base": "cap02", "pos": 700})
        self.assertEqual(json.loads((dest / "gen_state.json").read_text("utf-8")), {"total": 4, "complete": False})
        self.assertEqual(sorted(p.name for p in books.parent.iterdir()), ["books"])   # sin restos de .incoming

    def test_epub_solo(self):
        home = tmpdir(self)
        d = home / "books" / "x"; d.mkdir(parents=True)
        make_epub(d / "source.epub")
        (d / "gen_state.json").write_text('{"total": 0, "sentences": 0, "complete": false}', "utf-8")
        sizes = P.book_contents(d)
        self.assertIsNone(sizes["package"])
        self.assertEqual(sizes["epub"], (d / "source.epub").stat().st_size)
        P.export_epub(d, home / "x.epub")
        self.assertEqual(P.sniff(home / "x.epub"), "epub")
        with self.assertRaises(P.PackageError) as e:
            P.write_package(d, home / "x.storyteller")
        self.assertEqual(e.exception.code, "nothing")

    def test_cancelar_no_deja_nada(self):
        home = tmpdir(self)
        src = desktop_book(home / "a" / "books")
        out = home / "x.storyteller"
        with self.assertRaises(P.Cancelled):
            P.write_package(src, out, cancelled=lambda: True)
        self.assertEqual(sorted(p.name for p in home.iterdir()), ["a"])
        P.write_package(src, out)
        books = home / "b" / "books"
        calls = [0]

        def cancel_later():
            calls[0] += 1
            return calls[0] > 3
        with self.assertRaises(P.Cancelled):
            P.install_package(out, books, cancelled=cancel_later)
        self.assertEqual(list(books.iterdir()), [])
        self.assertEqual(sorted(p.name for p in books.parent.iterdir()), ["books"])

    def test_tamanos_y_avisos(self):
        self.assertIsNone(P.size_warning(10 * 1000 ** 2))
        self.assertEqual(P.size_warning(30 * 1000 ** 2), "mail")
        self.assertEqual(P.size_warning(3 * 1000 ** 3), "messenger")
        home = tmpdir(self)
        src = desktop_book(home / "books")
        sizes = P.book_contents(src)
        P.write_package(src, home / "x.storyteller")
        real = (home / "x.storyteller").stat().st_size
        self.assertLess(abs(sizes["package"] - real), 8192)  # lo que se avisa es lo que ocupa
        self.assertEqual(P.safe_filename('Cien años: "soledad"?', ".storyteller"), "Cien años soledad.storyteller")


@unittest.skipUnless(FFMPEG, "hace falta ffmpeg")
class DelMovil(unittest.TestCase):
    """Lo que llega del móvil: AAC en .m4a pasa a MP3 de 128k; el capítulo a medias, a WAV + MP3."""

    def test_narrado_en_el_movil(self):
        home = tmpdir(self)
        pkg = home / "Del movil.storyteller"
        mobile_like_package(pkg, home / "w")
        books = home / "books"
        dest = P.install_package(pkg, books)
        self.assertEqual(library_entry(books, dest), {"n": 2, "resumable": True, "title": "Del móvil"})
        codec, rate, dur = probe(dest / "cap01.mp3")
        self.assertEqual(codec, "mp3")
        self.assertAlmostEqual(rate, 128000, delta=4000)
        self.assertAlmostEqual(dur, 1.0, delta=0.15)
        self.assertFalse((dest / "cap01.m4a").exists())
        self.assertFalse(any(p.name.startswith("arrived-") for p in dest.iterdir()))
        man = json.loads((dest / "manifest.json").read_text("utf-8"))
        self.assertEqual([(e["base"], e["done"]) for e in man], [("cap01", True), ("cap02", False)])
        self.assertEqual((man[1]["sr"], man[1]["frames"]), (24000, 12000))
        self.assertTrue((dest / "cap02.wav").exists() and (dest / "cap02.mp3").exists())
        st = json.loads((dest / "gen_state.json").read_text("utf-8"))
        self.assertEqual(st, {"total": 5, "complete": False, "language": "es"})
        self.assertEqual(json.loads((dest / "playback.json").read_text("utf-8")), {"cap": 0, "base": "cap01", "pos": 400})
        self.assertEqual(json.loads((dest / "cap01.json").read_text("utf-8"))["cues"][1]["text"], "Frase 2.")
        # Y vuelve a salir igual: del escritorio otra vez al móvil.
        again = home / "otra.storyteller"
        m2 = P.write_package(dest, again)
        self.assertEqual([(c["base"], c["audio"], c["done"]) for c in m2["chapters"]],
                         [("cap01", "cap01.mp3", True), ("cap02", "cap02.wav", False)])
        self.assertEqual(m2["position"], {"base": "cap01", "pos": 400})

    def test_audiolibro_transcrito_en_el_movil(self):
        home = tmpdir(self)
        pkg = home / "a.storyteller"
        mobile_like_package(pkg, home / "w", kind="import")
        dest = P.install_package(pkg, home / "books")
        st = json.loads((dest / "gen_state.json").read_text("utf-8"))
        self.assertEqual((st["kind"], st["covered"], st["dur"], st["complete"]), ("import", 0.5, 1.0, False))
        self.assertTrue(C.book_resumable(dest))               # se reanuda la transcripción desde cap01.mp3
        self.assertEqual(probe(dest / "cap01.mp3")[0], "mp3")

    @unittest.skipUnless((DATA / "movil.storyteller").exists(), "falta la muestra del móvil")
    def test_muestra_escrita_por_el_movil(self):
        """tests/data/movil.storyteller sale de Package.kt (PackageTest.writesSampleForDesktop)."""
        home = tmpdir(self)
        m, _infos = P.read_manifest(DATA / "movil.storyteller")
        self.assertEqual((m["format"], m["version"]), ("storyteller", 1))
        self.assertTrue(m["app"].startswith("Storyteller Mobile"))
        books = home / "books"
        dest = P.install_package(DATA / "movil.storyteller", books)
        man = json.loads((dest / "manifest.json").read_text("utf-8"))
        self.assertEqual([e["base"] for e in man], [c["base"] for c in m["chapters"]])
        for e in man:
            self.assertEqual(probe(dest / f"{e['base']}.mp3")[0], "mp3")
            self.assertEqual(len(json.loads((dest / f"{e['base']}.json").read_text("utf-8"))["cues"]), e["n"])
        partial = [e for e in man if not e["done"]]
        self.assertEqual(len(partial), 1)
        self.assertTrue((dest / f"{partial[0]['base']}.wav").exists())
        self.assertEqual(json.loads((dest / "playback.json").read_text("utf-8"))["base"], m["position"]["base"])
        self.assertTrue(C.book_resumable(dest))
        self.assertEqual(P.sniff(dest / "source.epub"), "epub")


@unittest.skipUnless(FFMPEG, "hace falta ffmpeg")
class MuestraParaElMovil(unittest.TestCase):
    def test_la_muestra_del_escritorio_es_lo_que_escribe_este_codigo(self):
        """tests/data/escritorio.storyteller la lee el móvil en sus pruebas (copiada en su repo). Si el formato
        cambia aquí, este test obliga a rehacerla: STORYTELLER_WRITE_SAMPLE=1 la vuelve a escribir."""
        home = tmpdir(self)
        src = desktop_book(home / "books")
        out = home / "escritorio.storyteller"
        m = P.write_package(src, out, "Storyteller 1.3.3")
        if os.environ.get("STORYTELLER_WRITE_SAMPLE"):
            DATA.mkdir(exist_ok=True)
            shutil.copyfile(out, DATA / "escritorio.storyteller")
        sample, _infos = P.read_manifest(DATA / "escritorio.storyteller")
        for key in ("created",):
            sample.pop(key); m.pop(key)
        self.assertEqual(sample, json.loads(json.dumps(m)))


class Validar(unittest.TestCase):
    def zip(self, home, files, manifest=None):
        p = home / "x.storyteller"
        with zipfile.ZipFile(p, "w") as z:
            if manifest is not None:
                z.writestr("manifest.json", json.dumps(manifest))
            for n, data in files.items():
                z.writestr(n, data)
        return p

    def base(self, **kw):
        m = {"format": "storyteller", "version": 1, "title": "T", "kind": "narrate", "epub": None,
             "chapters": [{"id": 1, "base": "cap01", "n": 1, "done": True, "audio": "cap01.mp3", "cues": "cap01.json"}]}
        m.update(kw)
        return m

    def code(self, path):
        with self.assertRaises(P.PackageError) as e:
            P.read_manifest(path)
        return e.exception.code

    def test_lo_que_no_vale(self):
        home = tmpdir(self)
        ok = {"cap01.mp3": b"x", "cap01.json": b"{}"}
        self.assertEqual(P.read_manifest(self.zip(home, ok, self.base()))[0]["title"], "T")
        (home / "nozip.storyteller").write_bytes(b"hola")
        self.assertEqual(self.code(home / "nozip.storyteller"), "not_zip")
        self.assertEqual(self.code(self.zip(home, ok)), "not_package")
        self.assertEqual(self.code(self.zip(home, ok, self.base(format="otro"))), "not_package")
        self.assertEqual(self.code(self.zip(home, ok, self.base(version=2))), "newer")
        self.assertEqual(self.code(self.zip(home, ok, self.base(version="x"))), "bad_manifest")
        for bad in ("../cap01.mp3", "a/cap01.mp3", "C:cap01.mp3", "/cap01.mp3", "\\cap01.mp3", "cap01.exe",
                    "..cap01.mp3", "dir/"):
            with self.subTest(bad=bad):
                self.assertEqual(self.code(self.zip(home, dict(ok, **{bad: b"x"}), self.base())), "bad_name")
        self.assertEqual(self.code(self.zip(home, {"cap01.json": b"{}"}, self.base())), "missing")
        chap = self.base()["chapters"][0]
        self.assertEqual(self.code(self.zip(home, ok, self.base(chapters=[dict(chap, audio="cap02.mp3")]))),
                         "bad_name")
        self.assertEqual(self.code(self.zip(home, ok, self.base(chapters=[dict(chap, base="../x")]))), "bad_manifest")
        self.assertEqual(self.code(self.zip(home, ok, self.base(chapters=[chap, chap]))), "bad_manifest")
        self.assertEqual(self.code(self.zip(home, ok, self.base(epub="source.epub"))), "missing")
        self.assertEqual(self.code(self.zip(home, ok, self.base(title=" "))), "bad_manifest")
        old = P.MAX_TOTAL
        P.MAX_TOTAL = 1
        self.addCleanup(setattr, P, "MAX_TOTAL", old)
        self.assertEqual(self.code(self.zip(home, ok, self.base())), "too_big")

    def test_tamano_declarado_falso(self):
        """Un ZIP que dice ocupar menos de lo que suelta no se saca entero."""
        home = tmpdir(self)
        p = self.zip(home, {"cap01.mp3": b"a" * 5000, "cap01.json": b"{}"}, self.base())
        raw = bytearray(p.read_bytes())
        with zipfile.ZipFile(p) as z:
            info = z.getinfo("cap01.mp3")
        # Cambia el tamaño sin comprimir declarado en el directorio central a 10 bytes.
        idx = raw.find(b"cap01.mp3", raw.find(b"PK\x01\x02"))
        start = raw.rfind(b"PK\x01\x02", 0, idx)
        raw[start + 24:start + 28] = (10).to_bytes(4, "little")
        p.write_bytes(bytes(raw))
        with self.assertRaises(P.PackageError) as e:
            P.install_package(p, home / "books", convert=lambda *a: None)
        self.assertIn(e.exception.code, ("too_big", "not_zip"))
        self.assertFalse((home / "books" / "t").exists())

    def test_sniff(self):
        home = tmpdir(self)
        make_epub(home / "a.bin")
        self.assertEqual(P.sniff(home / "a.bin"), "epub")
        self.assertEqual(P.sniff(self.zip(home, {"cap01.mp3": b"x", "cap01.json": b"{}"}, self.base())), "package")
        (home / "t.txt").write_text("hola", "utf-8")
        self.assertIsNone(P.sniff(home / "t.txt"))


class YaExiste(unittest.TestCase):
    @unittest.skipUnless(FFMPEG, "hace falta ffmpeg")
    def test_no_pisa_y_hace_copia(self):
        home = tmpdir(self)
        books = home / "books"
        mine = desktop_book(books, partial=False)
        before = {p.name: p.read_bytes() for p in mine.iterdir()}
        pkg = home / "x.storyteller"
        P.write_package(mine, pkg)
        self.assertEqual(P.same_title(books, "LEYENDAS "), mine)
        title = P.copy_title(books, "Leyendas")
        self.assertEqual(title, "Leyendas (2)")
        dest = P.install_package(pkg, books, title=title)
        self.assertEqual(dest.name, "leyendas-2")
        self.assertEqual((dest / "title.txt").read_text("utf-8"), "Leyendas (2)")
        self.assertEqual({p.name: p.read_bytes() for p in mine.iterdir()}, before)   # el de antes, intacto
        self.assertEqual(P.copy_title(books, "Leyendas"), "Leyendas (3)")
        # Sin título nuevo tampoco pisa: va a otra carpeta.
        self.assertEqual(P.install_package(pkg, books).name, "leyendas-3")


# La ventana de verdad, aparte, con su propia carpeta de usuario y Qt sin pantalla.
PROBE = r"""
import json, shutil, sys, time
from pathlib import Path
root, pkg, out_dir = sys.argv[1], sys.argv[2], Path(sys.argv[3])
sys.path.insert(0, root)
sys.argv = ["storyteller.py", "--lang", "es"]
import storyteller as S
from PySide6.QtCore import QMimeData, QUrl, QPoint, Qt
from PySide6.QtGui import QDropEvent
app = S.QApplication.instance() or S.QApplication(sys.argv)
S.warn = lambda *a, **k: out.setdefault("avisos", []).append(a[1])
out = {}
win = S.Cuentacuentos()

def wait(w):
    t = time.time()
    while w.isRunning() or time.time() - t < 0.3:
        app.processEvents()
        if time.time() - t > 60: break
    app.processEvents()

# Soltar el paquete en la ventana: se abre como libro, en el punto de escucha.
md = QMimeData(); md.setUrls([QUrl.fromLocalFile(pkg)])
ev = QDropEvent(QPoint(10, 10), Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier)
win.dropEvent(ev)
app.processEvents(); time.sleep(0.1); app.processEvents()
wait(win._share_worker)
books = S.list_books()
out["biblioteca"] = [(b["title"], b["n"], b["resumable"]) for b in books]
out["reproductor"] = win.stack.currentWidget() is win.player
out["capitulo"] = win.player.cap

# Otra vez el mismo: pregunta, y con «sí» hace una copia sin tocar el que hay.
asked = []
win._ask_add_copy = lambda title, copy: asked.append((title, copy)) or True
win.open_file(pkg)
wait(win._share_worker)
out["pregunta"] = asked
out["biblioteca2"] = sorted(b["title"] for b in S.list_books())

# Exportar para compartir: elige el audiolibro y lo guarda donde se le dice.
first = [b for b in S.list_books() if b["title"] == asked[0][0]][0]
win._ask_share_kind = lambda title, sizes: out.setdefault("tamanos", sizes) and "package"
win._ask_share_path = lambda suggested, kind: str(out_dir / Path(suggested).name)
win._share_saved = lambda path, size: out.setdefault("guardado", path)
win.share_book(str(first["dir"]))
wait(win._share_worker)
win._ask_share_kind = lambda title, sizes: "epub"
win._share_saved = lambda path, size: out.setdefault("guardado_epub", path)
win.share_book(str(first["dir"]))
wait(win._share_worker)

# Un archivo que no es nada: aviso claro.
bad = out_dir / "nada.storyteller"; bad.write_text("hola", "utf-8")
win.open_file(str(bad))
win.player.stop()
print("JSON:" + json.dumps(out, ensure_ascii=False))
"""


@unittest.skipUnless(QT and FFMPEG, "hace falta PySide6 y ffmpeg")
class Ventana(unittest.TestCase):
    def test_soltar_abrir_copiar_y_exportar(self):
        home = tmpdir(self)
        work = home / "trabajo"
        pkg = work / "Del movil.storyteller"
        mobile_like_package(pkg, work / "w")
        outd = home / "salida"; outd.mkdir()
        (home / "cuentacuentos" / "engine").mkdir(parents=True)
        for f in (ROOT / "engine").glob("*.py"):
            shutil.copyfile(f, home / "cuentacuentos" / "engine" / f.name)
        env = dict(os.environ, USERPROFILE=str(home), HOME=str(home), QT_QPA_PLATFORM="offscreen",
                   PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", CUDA_VISIBLE_DEVICES="-1",
                   STORYTELLER_LANG="es")
        r = subprocess.run([sys.executable, "-c", PROBE, str(ROOT), str(pkg), str(outd)], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", env=env, cwd=home, timeout=240)
        self.assertEqual(r.returncode, 0, r.stderr[-2500:])
        out = json.loads(r.stdout.split("JSON:", 1)[1])
        self.assertEqual(out["biblioteca"], [["Del móvil", 2, True]])
        self.assertTrue(out["reproductor"])
        self.assertEqual(out["capitulo"], 0)
        self.assertEqual(out["pregunta"], [["Del móvil", "Del móvil (2)"]])
        self.assertEqual(out["biblioteca2"], ["Del móvil", "Del móvil (2)"])
        self.assertTrue(out["guardado"].endswith("Del móvil.storyteller"))
        self.assertTrue(out["guardado_epub"].endswith("Del móvil.epub"))
        self.assertEqual(P.sniff(out["guardado"]), "package")
        self.assertEqual(P.sniff(out["guardado_epub"]), "epub")
        m, _i = P.read_manifest(out["guardado"])
        self.assertEqual([c["audio"] for c in m["chapters"]], ["cap01.mp3", "cap02.wav"])
        self.assertEqual(out["avisos"], ["Este archivo no es un libro de Storyteller (.storyteller) o está dañado."])
        self.assertTrue((home / "cuentacuentos" / "books" / "del-movil").is_dir())
        # Lo real del usuario no se ha tocado: todo fue a la carpeta temporal.
        self.assertFalse((home / "cuentacuentos" / "books" / "leyendas").exists())


if __name__ == "__main__":
    unittest.main()
