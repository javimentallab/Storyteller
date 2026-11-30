# -*- coding: utf-8 -*-
"""
Storyteller — compartir un libro por mensaje: el paquete «.storyteller».

Un ZIP plano con manifest.json (formato y versión, título, capítulos, punto de escucha), el EPUB, el audio
de cada capítulo y sus subtítulos. Lo escribe y lo lee también la app del móvil (Package.kt): el formato
está en docs/share-format.md y los dos lados se prueban con un paquete de muestra del otro.
Sin Qt ni textos de interfaz: los fallos salen como PackageError con un código.
"""
import json, os, re, shutil, subprocess, time, zipfile, zlib
from pathlib import Path

from st_core import _atomic_write, _wav_layout, read_gen_state, resume_index, slug, free_book_name

FORMAT = "storyteller"
VERSION = 1                                   # la que escribe y la más nueva que sabe leer
EXTENSION = ".storyteller"

# Límites al leer un paquete que llega de fuera.
MAX_ENTRIES = 20000
MAX_MANIFEST = 4 * 1024 * 1024
MAX_JSON = 64 * 1024 * 1024
MAX_TOTAL = 8 * 1024 ** 3                     # 8 GB sin comprimir: un audiolibro largo en WAV no llega
AUDIO_EXT = ("mp3", "m4a", "mp4", "aac", "ogg", "oga", "opus", "flac", "wav", "wma", "webm")
NAME = re.compile(r"(?:source\.epub|cap\d{2,4}\.(?:json|" + "|".join(AUDIO_EXT) + r"))")
BASE = re.compile(r"cap\d{2,4}")

# Lo que suelen aceptar las mensajerías: WhatsApp y Telegram, hasta 2 GB; el correo, unos 25 MB.
MESSENGER_LIMIT = 2 * 1000 ** 3
MAIL_LIMIT = 25 * 1000 ** 2


class PackageError(Exception):
    """code: not_zip, not_package, newer, bad_manifest, bad_name, missing, too_big, convert, nothing, cancelled."""

    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = str(detail)


class Cancelled(PackageError):
    def __init__(self):
        super().__init__("cancelled")


def _json(path):
    try:
        return json.loads(Path(path).read_text("utf-8"))
    except Exception:
        return None


def book_title(d):
    d = Path(d)
    try:
        t = (d / "title.txt").read_text("utf-8").strip()
    except OSError:
        t = ""
    return t or d.name.replace("-", " ").capitalize()


def safe_filename(title, ext):
    """Nombre de archivo para el título: sin lo que Windows o Android no admiten en un nombre."""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", title)
    name = re.sub(r"\s+", " ", name).strip(" .")[:120].strip(" .")
    return (name or "libro") + ext


# ---------------------------------------------------------------- qué hay en un libro

def _chapters(d):
    """[(entrada del índice, fichero de audio, recortar a frames)] de lo narrado del libro, en orden."""
    d = Path(d)
    st = read_gen_state(d) or {}
    imported = st.get("kind") == "import"
    out = []
    for e in resume_index(d):
        base = str(e.get("base") or "")
        if not BASE.fullmatch(base) or not (d / f"{base}.json").is_file():
            continue
        done = bool(e.get("done", True))
        n = int(e.get("n") or 0)
        if imported:
            audio = d / f"{base}.mp3"
            if audio.is_file():
                out.append((e, audio, 0))
            continue
        if done:
            audio = d / f"{base}.mp3"
            if audio.is_file():
                out.append((e, audio, 0))
            continue
        if n <= 0:
            continue
        frames = int(e.get("frames") or 0)
        wav = d / f"{base}.wav"
        if frames > 0 and int(e.get("sr") or 0) > 0 and wav.is_file():
            out.append((e, wav, frames))                  # el motor lo deja en WAV: se reanuda de ahí
        elif (d / f"{base}.mp3").is_file():
            out.append((e, d / f"{base}.mp3", 0))         # narrado en el servidor: solo el mp3 parcial
    return out


def book_contents(d):
    """Lo que se puede compartir de un libro: {'epub': bytes o None, 'package': bytes o None}.
    package es None si no hay nada narrado (entonces se comparte el EPUB)."""
    d = Path(d)
    epub = d / "source.epub"
    chapters = _chapters(d)
    epub_size = epub.stat().st_size if epub.is_file() else None
    if not chapters:
        return {"epub": epub_size, "package": None}
    size = sum((_wav_cut(a, fr)[2] + 44 if fr else a.stat().st_size)
               + (d / f"{e['base']}.json").stat().st_size for e, a, fr in chapters)
    return {"epub": epub_size, "package": size + (epub_size or 0) + 4096}


def size_warning(size):
    """'messenger' si pasa de lo que aceptan WhatsApp y Telegram, 'mail' si solo del correo, None si cabe."""
    if size is None:
        return None
    if size > MESSENGER_LIMIT:
        return "messenger"
    if size > MAIL_LIMIT:
        return "mail"
    return None


def _playback(d, chapters):
    try:
        pb = json.loads((Path(d) / "playback.json").read_text("utf-8"))
        pos = int(pb.get("pos", 0))
    except Exception:
        return None
    bases = [e["base"] for e, _a, _f in chapters]
    base = pb.get("base")
    if base not in bases:
        try:
            full = resume_index(d)
            base = full[int(pb.get("cap", 0))]["base"] if base is None else None
        except Exception:
            base = None
    if base not in bases or pos < 0:
        return None
    return {"base": base, "pos": pos}


# ---------------------------------------------------------------- escribir

def _copy(src, dst, limit, step):
    """Copia src (fichero abierto) en dst hasta limit bytes (None = todo), avisando con step(n)."""
    left = limit
    while True:
        want = 1024 * 1024 if left is None else min(1024 * 1024, left)
        if want <= 0:
            break
        buf = src.read(want)
        if not buf:
            break
        dst.write(buf)
        step(len(buf))
        if left is not None:
            left -= len(buf)


def _wav_cut(path, frames):
    """(cabecera WAV nueva, inicio de los datos, bytes de datos) para quedarse con frames muestras."""
    lay = _wav_layout(path)
    if not lay:
        raise PackageError("bad_manifest", f"{Path(path).name}: not a WAV")
    off, ch, bps, sr = lay
    size = min(frames * ch * bps, os.path.getsize(path) - off)
    size -= size % (ch * bps)
    head = (b"RIFF" + (36 + size).to_bytes(4, "little") + b"WAVEfmt " + (16).to_bytes(4, "little")
            + (1).to_bytes(2, "little") + ch.to_bytes(2, "little") + sr.to_bytes(4, "little")
            + (sr * ch * bps).to_bytes(4, "little") + (ch * bps).to_bytes(2, "little")
            + (bps * 8).to_bytes(2, "little") + b"data" + size.to_bytes(4, "little"))
    return head, off, size


def write_package(d, out, app="Storyteller", progress=lambda done, total: None, cancelled=lambda: False):
    """Escribe en out el paquete .storyteller del libro d. Primero a un temporal: si se cancela o falla,
    out no queda a medias. Devuelve el manifest escrito."""
    d, out = Path(d), Path(out)
    chapters = _chapters(d)
    if not chapters:
        raise PackageError("nothing")
    st = read_gen_state(d) or {}
    imported = st.get("kind") == "import"
    epub = d / "source.epub"
    entries = []
    for e, audio, frames in chapters:
        base = e["base"]
        cues = _json(d / f"{base}.json") or {}
        done = bool(e.get("done", True))
        if not done and not imported and isinstance(cues.get("cues"), list):
            cues = dict(cues, cues=cues["cues"][:int(e.get("n") or 0)])   # sin audio detrás, sobran
        entry = {"id": int(e["id"]), "base": base, "title": e.get("title") or cues.get("title") or "",
                 "n": int(e.get("n") or 0), "duration": float(e.get("duration") or cues.get("duration") or 0),
                 "done": done, "audio": f"{base}{audio.suffix.lower()}", "cues": f"{base}.json"}
        if frames:
            entry["sr"] = int(e.get("sr") or 0)
            entry["frames"] = frames
        entries.append((entry, audio, frames, cues))
    manifest = {
        "format": FORMAT, "version": VERSION, "app": app,
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "title": book_title(d), "kind": "import" if imported else "narrate",
        "complete": bool(st.get("complete", True)),
        "total": int(st.get("total") or len(entries)),
        "epub": "source.epub" if epub.is_file() else None,
        "chapters": [x[0] for x in entries],
        "position": _playback(d, chapters),
    }
    if imported:
        manifest["covered"] = float(st.get("covered") or 0)
        manifest["dur"] = float(st.get("dur") or 0)
    if st.get("language"):
        manifest["language"] = st["language"]
    total = sum((_wav_cut(a, fr)[2] + 44 if fr else a.stat().st_size) for _e, a, fr, _c in entries)
    total += epub.stat().st_size if epub.is_file() else 0
    done = [0]

    def step(n):
        if cancelled():
            raise Cancelled()
        done[0] += n
        progress(done[0], total)

    tmp = out.with_name(out.name + ".part")
    try:
        with zipfile.ZipFile(tmp, "w", allowZip64=True) as z:
            z.writestr(zipfile.ZipInfo("manifest.json", time.localtime()[:6]),
                       json.dumps(manifest, ensure_ascii=False, indent=1), zipfile.ZIP_DEFLATED)
            if epub.is_file():
                with open(epub, "rb") as src, z.open(zipfile.ZipInfo("source.epub", time.localtime()[:6]), "w",
                                                      force_zip64=True) as dst:
                    _copy(src, dst, None, step)
            for entry, audio, frames, cues in entries:
                info = zipfile.ZipInfo(entry["audio"], time.localtime()[:6])
                with open(audio, "rb") as src, z.open(info, "w", force_zip64=True) as dst:
                    if frames:
                        head, off, size = _wav_cut(audio, frames)
                        dst.write(head); step(len(head))
                        src.seek(off)
                        _copy(src, dst, size, step)
                    else:
                        _copy(src, dst, None, step)
                z.writestr(zipfile.ZipInfo(entry["cues"], time.localtime()[:6]),
                           json.dumps(cues, ensure_ascii=False), zipfile.ZIP_DEFLATED)
                if cancelled():
                    raise Cancelled()
        os.replace(tmp, out)
    except BaseException:
        try: tmp.unlink()
        except OSError: pass
        raise
    return manifest


def export_epub(d, out, progress=lambda done, total: None, cancelled=lambda: False):
    """Copia el EPUB del libro a out (también vía un temporal)."""
    src_path = Path(d) / "source.epub"
    if not src_path.is_file():
        raise PackageError("nothing")
    out = Path(out)
    total = src_path.stat().st_size
    done = [0]

    def step(n):
        if cancelled():
            raise Cancelled()
        done[0] += n
        progress(done[0], total)

    tmp = out.with_name(out.name + ".part")
    try:
        with open(src_path, "rb") as src, open(tmp, "wb") as dst:
            _copy(src, dst, None, step)
        os.replace(tmp, out)
    except BaseException:
        try: tmp.unlink()
        except OSError: pass
        raise


# ---------------------------------------------------------------- leer

def sniff(path):
    """'package', 'epub' o None, por el contenido (no por la extensión: las mensajerías la cambian)."""
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if "manifest.json" in names:
                try:
                    m = json.loads(z.read("manifest.json")[:MAX_MANIFEST])
                except Exception:
                    return None
                return "package" if isinstance(m, dict) and m.get("format") == FORMAT else None
            if "mimetype" in names and z.read("mimetype")[:64].strip() == b"application/epub+zip":
                return "epub"
            if any(n.endswith(".opf") for n in names):
                return "epub"
    except (zipfile.BadZipFile, OSError, ValueError):
        return None
    return None


def read_manifest(path):
    """Abre y valida el paquete. Devuelve (manifest, {nombre: ZipInfo}). Salta PackageError si no vale."""
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError, ValueError) as e:
        raise PackageError("not_zip", e)
    with z:
        infos = z.infolist()
        if len(infos) > MAX_ENTRIES:
            raise PackageError("too_big", f"{len(infos)} entries")
        by_name = {}
        for i in infos:
            n = i.filename
            # Plano: ni carpetas, ni rutas absolutas, ni «..», ni nombres que no sean los del formato.
            if n.endswith("/") or "/" in n or "\\" in n or ".." in n or ":" in n or n.startswith("."):
                raise PackageError("bad_name", n)
            if n != "manifest.json" and not NAME.fullmatch(n):
                raise PackageError("bad_name", n)
            if n in by_name:
                raise PackageError("bad_name", n)
            by_name[n] = i
        if "manifest.json" not in by_name:
            raise PackageError("not_package")
        if by_name["manifest.json"].file_size > MAX_MANIFEST:
            raise PackageError("too_big", "manifest.json")
        try:
            m = json.loads(z.read("manifest.json").decode("utf-8"))
        except Exception as e:
            raise PackageError("bad_manifest", e)
    if not isinstance(m, dict) or m.get("format") != FORMAT:
        raise PackageError("not_package")
    try:
        version = int(m.get("version"))
    except (TypeError, ValueError):
        raise PackageError("bad_manifest", "version")
    if version > VERSION:
        raise PackageError("newer", version)
    if version < 1:
        raise PackageError("bad_manifest", "version")
    if sum(i.file_size for i in by_name.values()) > MAX_TOTAL:
        raise PackageError("too_big")
    if not isinstance(m.get("title"), str) or not m["title"].strip():
        raise PackageError("bad_manifest", "title")
    if m.get("kind", "narrate") not in ("narrate", "import"):
        raise PackageError("bad_manifest", "kind")
    chapters = m.get("chapters")
    if not isinstance(chapters, list):
        raise PackageError("bad_manifest", "chapters")
    seen_ids, seen_bases = set(), set()
    for c in chapters:
        if not isinstance(c, dict):
            raise PackageError("bad_manifest", "chapter")
        base = c.get("base")
        if not isinstance(base, str) or not BASE.fullmatch(base) or base in seen_bases:
            raise PackageError("bad_manifest", f"base {base!r}")
        try:
            cid = int(c.get("id"))
        except (TypeError, ValueError):
            raise PackageError("bad_manifest", f"{base}: id")
        if cid in seen_ids or not 1 <= cid <= 9999:
            raise PackageError("bad_manifest", f"{base}: id")
        seen_ids.add(cid); seen_bases.add(base)
        for key in ("audio", "cues"):
            name = c.get(key)
            if not isinstance(name, str) or not NAME.fullmatch(name) or not name.startswith(base + "."):
                raise PackageError("bad_name", f"{base}: {name!r}")
            if name not in by_name:
                raise PackageError("missing", name)
        if not c["cues"].endswith(".json") or c["audio"].endswith(".json"):
            raise PackageError("bad_name", base)
        if by_name[c["cues"]].file_size > MAX_JSON:
            raise PackageError("too_big", c["cues"])
    epub = m.get("epub")
    if epub is not None and (epub != "source.epub" or epub not in by_name):
        raise PackageError("missing", "source.epub")
    if m.get("kind") == "import" and len(chapters) != 1:
        raise PackageError("bad_manifest", "import")
    return m, by_name


def same_title(books, title):
    """La carpeta de un libro de la biblioteca con ese título, o None."""
    want = title.strip().casefold()
    books = Path(books)
    if not books.is_dir():
        return None
    for d in sorted(books.iterdir()):
        if d.is_dir() and (d / "manifest.json").exists() and book_title(d).casefold() == want:
            return d
    return None


def copy_title(books, title):
    """«Título (2)», «Título (3)»…: el primero que no tenga ya un libro."""
    n = 2
    while same_title(books, f"{title} ({n})"):
        n += 1
    return f"{title} ({n})"


def _extract(z, info, dst, step, limit):
    """Saca una entrada sin fiarse del tamaño que declara: corta si pasa de él o de limit."""
    cap = min(info.file_size, limit)
    got = 0
    with z.open(info) as src, open(dst, "wb") as out:
        while True:
            buf = src.read(1024 * 1024)
            if not buf:
                break
            got += len(buf)
            if got > cap:
                raise PackageError("too_big", info.filename)
            out.write(buf)
            step(len(buf))


def ffmpeg_to_mp3(src, dst, cancelled=lambda: False):
    """Al MP3 de 128k del escritorio, con el ffmpeg que usa la app (el del PATH)."""
    tmp = str(dst) + ".tmp.mp3"
    try:
        p = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vn", "-codec:a", "libmp3lame",
                              "-b:a", "128k", tmp], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                             creationflags=0x08000000 if os.name == "nt" else 0)
    except OSError as e:
        raise PackageError("convert", e)
    with p:
        while True:
            try:
                _out, err = p.communicate(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                if cancelled():
                    p.kill(); p.communicate()
                    try: os.unlink(tmp)
                    except OSError: pass
                    raise Cancelled()
    err = (err or b"").decode("utf-8", "replace")
    if p.returncode != 0 or not os.path.exists(tmp):
        try: os.unlink(tmp)
        except OSError: pass
        raise PackageError("convert", err[-300:] or f"rc={p.returncode}")
    os.replace(tmp, dst)


def install_package(path, books, title=None, progress=lambda done, total: None, cancelled=lambda: False,
                    convert=ffmpeg_to_mp3):
    """Crea en books un libro nuevo con lo que trae el paquete: capítulos (el audio que no es MP3 pasa a MP3
    de 128k), subtítulos, EPUB, estado y punto de escucha. Nunca pisa un libro: va a una carpeta nueva, que
    solo aparece en la biblioteca cuando está entera. title cambia el título (una copia). Devuelve la carpeta."""
    m, by_name = read_manifest(path)
    books = Path(books)
    books.mkdir(parents=True, exist_ok=True)
    title = (title or m["title"]).strip()
    name = free_book_name(books, slug(title))
    stage = books.parent / f".incoming-{name}"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    imported = m.get("kind") == "import"
    chapters = sorted(m["chapters"], key=lambda c: int(c["id"]))
    total = sum(i.file_size for i in by_name.values()) or 1
    done = [0]

    def step(n):
        if cancelled():
            raise Cancelled()
        done[0] += n
        progress(min(done[0], total), total)

    try:
        with zipfile.ZipFile(path) as z:
            if m.get("epub"):
                _extract(z, by_name["source.epub"], stage / "source.epub", step, MAX_TOTAL)
            index = []
            for c in chapters:
                base = c["base"]
                cues_raw = z.read(by_name[c["cues"]])
                if len(cues_raw) > MAX_JSON:
                    raise PackageError("too_big", c["cues"])
                try:
                    cues = json.loads(cues_raw.decode("utf-8"))
                    if not isinstance(cues, dict) or not isinstance(cues.get("cues", []), list):
                        raise ValueError("cues")
                except Exception as e:
                    raise PackageError("bad_manifest", f"{c['cues']}: {e}")
                step(len(cues_raw))
                audio_name = c["audio"]
                ext = audio_name.rsplit(".", 1)[1]
                got = stage / ("arrived-" + audio_name)
                _extract(z, by_name[audio_name], got, step, MAX_TOTAL)
                done_ch = bool(c.get("done", True))
                frames = int(c.get("frames") or 0)
                sr = int(c.get("sr") or 0)
                entry = {"id": int(c["id"]), "base": base, "title": str(c.get("title") or cues.get("title") or ""),
                         "n": int(c.get("n") or len(cues.get("cues", []))),
                         "duration": round(float(c.get("duration") or cues.get("duration") or 0), 3),
                         "done": done_ch}
                partial_wav = not done_ch and not imported and ext == "wav"
                if partial_wav:
                    # A medias: el motor reanuda del WAV (recortado a frames); el MP3, para exportar y escuchar.
                    lay = _wav_layout(got)
                    if not lay:
                        raise PackageError("bad_manifest", f"{audio_name}: not a WAV")
                    _off, ch, bps, wsr = lay
                    have = (got.stat().st_size - lay[0]) // (ch * bps)
                    frames = min(frames or have, have)
                    entry["sr"] = sr or wsr
                    entry["frames"] = frames
                    os.replace(got, stage / f"{base}.wav")
                    convert(stage / f"{base}.wav", stage / f"{base}.mp3", cancelled)
                elif ext == "mp3":
                    os.replace(got, stage / f"{base}.mp3")
                else:
                    convert(got, stage / f"{base}.mp3", cancelled)
                    got.unlink()
                if not done_ch and not imported and not partial_wav:
                    entry["sr"] = 0; entry["frames"] = 0
                cues.setdefault("title", entry["title"])
                cues.setdefault("duration", entry["duration"])
                _atomic_write(stage / f"{base}.json", json.dumps(cues, ensure_ascii=False))
                index.append(entry)
        _atomic_write(stage / "title.txt", title)
        pos = m.get("position")
        if isinstance(pos, dict) and isinstance(pos.get("base"), str):
            for i, e in enumerate(index):
                if e["base"] == pos["base"]:
                    try:
                        ms = max(0, int(pos.get("pos") or 0))
                    except (TypeError, ValueError):
                        ms = 0
                    _atomic_write(stage / "playback.json", json.dumps({"cap": i, "base": e["base"], "pos": ms}))
                    break
        complete = bool(m.get("complete", True))
        if imported:
            state = {"total": 1, "complete": complete, "kind": "import",
                     "covered": float(m.get("covered") or 0), "dur": float(m.get("dur") or 0)}
        else:
            state = {"total": max(int(m.get("total") or 0), len(index)), "complete": complete}
        if m.get("language"):
            state["language"] = str(m["language"])[:16]
        _atomic_write(stage / "gen_state.json", json.dumps(state, ensure_ascii=False))
        _atomic_write(stage / "manifest.json", json.dumps(index, ensure_ascii=False, indent=2))
        dest = books / name
        os.replace(stage, dest)
        return dest
    except (zipfile.BadZipFile, zlib.error, EOFError) as e:   # lo que el ZIP dice no cuadra con lo que trae
        shutil.rmtree(stage, ignore_errors=True)
        raise PackageError("not_zip", e)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
