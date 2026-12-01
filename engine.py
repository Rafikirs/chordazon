"""
The chord engine: chord detection, key estimation, lyrics alignment and PDF layout.

Used by server.py. Nothing in this file talks to the web.
"""
import os
import re

from fpdf import FPDF

# ----------------------------------------------------------------------
# 1. Chord helpers
# ----------------------------------------------------------------------

# Note name -> number from 0 to 11 (C = 0, C# = 1, ...), used to compare chords
NOTES = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "F": 5,
         "F#": 6, "Gb": 6, "G": 7, "G#": 8, "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11}
MAJOR_KEY_NAMES = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
MINOR_KEY_NAMES = ["Cm", "C#m", "Dm", "Ebm", "Em", "Fm", "F#m", "Gm", "G#m", "Am", "Bbm", "Bm"]
# The 7 chords of a major scale: (distance from the tonic, chord kind)
SCALE_CHORDS = {(0, "maj"), (2, "min"), (4, "min"), (5, "maj"), (7, "maj"), (9, "min"), (11, "dim")}


def simplify_chord(chord):
    """'A:min7' becomes 'Am7', 'C:maj' becomes 'C', 'N' (silence) becomes None."""
    if chord == "N":
        return None
    if ":" not in chord:
        return chord
    root, quality = chord.split(":", 1)
    quality = quality.split("/")[0]       # ignore the bass note ("maj/3" becomes "maj")
    if quality == "maj":
        quality = ""
    elif quality.startswith("min"):
        quality = "m" + quality[3:]
    elif quality.startswith("hdim"):
        quality = "m7b5"
    return root + quality


def parse_chord(chord):
    """'A:min7' becomes (9, 'min'). Returns None for a silence."""
    if chord == "N":
        return None
    root, _, quality = chord.partition(":")
    if root not in NOTES:
        return None
    if quality.startswith("min"):
        kind = "min"
    elif quality.startswith(("dim", "hdim")):
        kind = "dim"
    else:
        kind = "maj"
    return NOTES[root], kind


def find_key(chords):
    """Estimates the key: the scale that contains the most chords (weighted by how long they last)."""
    durations = {}
    last = None
    for c in chords:
        parsed = parse_chord(c["chord"])
        if parsed is None:
            continue
        durations[parsed] = durations.get(parsed, 0) + (c["end_time"] - c["start_time"])
        last = parsed
    if not durations:
        return None
    best_key, best_score = 0, -1
    for k in range(12):
        score = sum(t for (pitch_class, kind), t in durations.items()
                    if ((pitch_class - k) % 12, kind) in SCALE_CHORDS)
        if score > best_score:
            best_key, best_score = k, score
    k = best_key
    # A major scale and its relative minor share the same chords: break the tie
    major_weight = sum(t for (pitch_class, kind), t in durations.items() if pitch_class == k and kind == "maj")
    minor_weight = sum(t for (pitch_class, kind), t in durations.items()
                       if pitch_class == (k + 9) % 12 and kind == "min")
    if last == (k, "maj"):
        major_weight += 10
    if last == ((k + 9) % 12, "min"):
        minor_weight += 10
    if minor_weight > major_weight:
        return MINOR_KEY_NAMES[(k + 9) % 12]
    return MAJOR_KEY_NAMES[k]


# ----------------------------------------------------------------------
# 2. Getting the chords and the lyrics
# ----------------------------------------------------------------------

def find_chords(audio_file):
    """Analyzes the audio with lv-chordia and returns the list of chords with their times."""
    if os.environ.get("FAKE_CHORDS"):          # test mode, without the real model
        cycle = ["A:min", "F:maj", "C:maj", "G:maj", "A:min7", "D:min", "E:7", "A:min"]
        chords, t, i = [], 0.0, 0
        while t < 200:
            d = 1.5 + (i % 3) * 0.7
            chords.append({"start_time": t, "end_time": t + d, "chord": cycle[i % len(cycle)]})
            t += d
            i += 1
        return chords
    return _chords_with_lv_chordia(os.path.abspath(audio_file))


# lv-chordia uses 5 models and averages their answers. With NUM_MODELS=5 the result is identical
# to lv-chordia's own; with fewer models it is faster but a little less accurate.
NUM_MODELS = int(os.environ.get("NUM_MODELS", "5"))
NUM_CORES = int(os.environ.get("NUM_CORES", "1"))     # number of CPUs given to the service


def _chords_with_lv_chordia(path):
    """Same computation as lv_chordia.chord_recognition, with timings and an adjustable number of models."""
    import importlib.resources
    import time
    import numpy as np
    import torch
    from lv_chordia.chordnet_ismir_naive import ChordNet
    from lv_chordia.extractors.cqt import CQTV2
    from lv_chordia.extractors.xhmm_ismir import XHMMDecoder
    from lv_chordia.mir import DataEntry, io
    from lv_chordia.mir.nn.train import NetworkInterface
    from lv_chordia.settings import DEFAULT_HOP_LENGTH, DEFAULT_SR

    torch.set_num_threads(max(1, NUM_CORES))
    model_names = ["joint_chord_net_ismir_naive_v1.0_reweight(0.0,10.0)_s%d.best" % i
                   for i in range(5)][:max(1, NUM_MODELS)]
    t0 = time.time()
    with importlib.resources.path("lv_chordia.data", "submission_chord_list.txt") as chord_list_file:
        hmm = XHMMDecoder(template_file=str(chord_list_file))
    entry = DataEntry()
    entry.prop.set("sr", DEFAULT_SR)
    entry.prop.set("hop_length", DEFAULT_HOP_LENGTH)
    entry.append_file(path, io.MusicIO, "music")
    entry.append_extractor(CQTV2, "cqt")
    entry.cqt                                            # reads the audio and computes the frequency analysis
    t_audio = time.time() - t0
    probabilities = []
    t1 = time.time()
    for name in model_names:
        network = NetworkInterface(ChordNet(None), name, load_checkpoint=False)
        probabilities.append(network.inference(entry.cqt))
    t_models = time.time() - t1
    probabilities = [np.mean([p[i] for p in probabilities], axis=0) for i in range(len(probabilities[0]))]
    t2 = time.time()
    segments = hmm.decode_to_chordlab(entry, probabilities, False)
    print(f"TIMING detail audio+features={t_audio:.1f}s models({len(model_names)})={t_models:.1f}s "
          f"decode={time.time() - t2:.1f}s cores={max(1, NUM_CORES)}", flush=True)
    return [{"start_time": float(f"{s[0]:.2f}"), "end_time": float(f"{s[1]:.2f}"), "chord": str(s[2])}
            for s in segments]


def warm_up():
    """Runs the engine once on a synthetic sound, so the first real song does not have to wait
    for the compilations and loading that happen on the very first call."""
    if os.environ.get("FAKE_CHORDS"):
        return
    import shutil
    import tempfile
    import numpy as np
    import soundfile as sf
    sample_rate, seconds = 22050, 20
    t = np.arange(sample_rate * seconds) / sample_rate
    signal = np.zeros_like(t)
    progression = [[220.0, 277.2, 329.6], [174.6, 220.0, 261.6], [261.6, 329.6, 392.0], [196.0, 246.9, 293.7]]
    for i in range(0, seconds, 2):
        piece = slice(i * sample_rate, (i + 2) * sample_rate)
        for frequency in progression[(i // 2) % 4]:
            signal[piece] += np.sin(2 * np.pi * frequency * t[piece]) * 0.2
    folder = tempfile.mkdtemp(prefix="warmup_")
    path = os.path.join(folder, "warmup.wav")
    try:
        sf.write(path, signal.astype(np.float32), sample_rate)
        find_chords(path)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def parse_lrc(lrc_text):
    """Turns LRCLIB synced lyrics ('[01:23.45] text') into a list of {time, text}."""
    lines = []
    for line in (lrc_text or "").splitlines():
        m = re.match(r"\[(\d+):(\d+(?:\.\d+)?)\]\s*(.*)", line)
        if m:
            lines.append({"time": int(m.group(1)) * 60 + float(m.group(2)), "text": m.group(3)})
    return lines


def blocks_for_web(lines):
    """Simple version for the web page: each block = one chord line (text) + one lyrics line."""
    blocks = []
    for line in lines:
        if "raw" in line:
            blocks.append({"chords": line["raw"], "text": ""})
        else:
            blocks.append({"chords": chord_line_to_text(line["chords"]) if line["chords"] else "",
                           "text": line["text"]})
    return blocks


# ----------------------------------------------------------------------
# 3. Alignment: each line = a text + the list of (position, chord)
# ----------------------------------------------------------------------

def align_chords_to_lyrics(chords, lyrics):
    """For each lyrics line, finds the chords and their position in the line."""
    output = []
    for i, line in enumerate(lyrics):
        start = line["time"]
        end = lyrics[i + 1]["time"] if i + 1 < len(lyrics) else start + 5
        text = line["text"]
        width = max(len(text), 1)
        duration = max(end - start, 0.001)
        placement = []          # list of (position in the line, chord name)
        written_length = 0      # length of the chord line as plain text
        previous = None
        for c in chords:
            name = simplify_chord(c["chord"])
            if name is None or c["end_time"] <= start or c["start_time"] >= end:
                continue
            if name == previous:
                continue
            previous = name
            position = max(int((c["start_time"] - start) / duration * width), 0)
            if placement:
                position = max(position, written_length + 1)
            placement.append((position, name))
            written_length = position + len(name)
        output.append({"text": text, "chords": placement})
    return output


def chord_grid(chords, per_line=8):
    """Without lyrics: the list of chords, 8 per line, with the start time."""
    names = []
    previous = None
    for c in chords:
        name = simplify_chord(c["chord"])
        if name is None or name == previous:
            continue
        previous = name
        names.append((c["start_time"], name))
    lines = []
    for i in range(0, len(names), per_line):
        group = names[i:i + per_line]
        minutes, seconds = divmod(int(group[0][0]), 60)
        raw = f"[{minutes:02d}:{seconds:02d}]  " + "  ".join(name for _, name in group)
        lines.append({"raw": raw})
    return lines


def chord_line_to_text(placement):
    """Turns [(0, 'Am'), (9, 'F')] into 'Am       F' (for the .txt file)."""
    line = ""
    for position, name in placement:
        line = line.ljust(position) + name
    return line


def to_plain_text(title, artist, key, lines):
    """Plain text version, with the chords above the lyrics."""
    output = [f"{title} - {artist}"]
    if key:
        output.append(f"Key: {key}")
    output.append("")
    for line in lines:
        if "raw" in line:
            output.append(line["raw"])
            continue
        if line["chords"]:
            output.append(chord_line_to_text(line["chords"]))
        output.append(line["text"])
    return "\n".join(output)


# ----------------------------------------------------------------------
# 4. PDF styles
# ----------------------------------------------------------------------
# A style is a small dictionary of settings: change the values
# (colors are (red, green, blue) from 0 to 255) to create your own.

STYLES = {
    "songbook": {
        "font": "LiberationMono", "chord_font": "LiberationMono",    # lyrics and chords in Liberation Mono
        "size": 10.5, "chord_size_plus": 0,           # lyrics size; chords have the same size
        "text_style": "", "chord_style": "B",         # chords in bold, lyrics in regular
        "text_color": (40, 30, 25),                   # lyrics and artist name
        "chord_color": (50, 90, 185),                 # chords: blue
        "chord_stroke": 0,                            # 0 = the font's bold; 0.1 to 0.3 = draw the text twice to thicken it (useful if the font has no bold)
        "background": None, "highlight": None,        # None = white background
        "chord_line_height": 5.5, "text_line_height": 6, "line_gap": 3,
        "header": "classic",
        "header_color": (38, 66, 128),                # title and rules: navy blue
        "pill_color": (215, 228, 250),                # key pill: pale blue
        "header_gap": 2,                              # distance between the header and the first line
    },
}


def sanitize_text(text):
    """The PDF fonts only know latin-1 characters: replace the other ones."""
    replacements = {"’": "'", "‘": "'", "“": '"', "”": '"', "…": "...",
                    "–": "-", "—": "-", "œ": "oe", "Œ": "OE"}
    for old, new in replacements.items():
        text = text.replace(old, new)
    return text.encode("latin-1", "replace").decode("latin-1")


FONTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")


class PdfDocument(FPDF):
    """A PDF that loads the fonts (from the "fonts" folder) and paints a background if the style has one."""

    def __init__(self, background=None):
        super().__init__()
        self.background = background
        # (family, style, file): header in FreeSerif, lyrics in Liberation Mono, chords in Liberation Mono bold
        for family, font_style, file_name in [("FreeSerif", "B", "FreeSerifBold.ttf"),
                                              ("FreeSerif", "I", "FreeSerifItalic.ttf"),
                                              ("LiberationMono", "", "LiberationMono-Regular.ttf"),
                                              ("LiberationMono", "B", "LiberationMono-Bold.ttf")]:
            path = os.path.join(FONTS_DIR, file_name)
            if not os.path.exists(path):
                print(f"Font not found: {path}")
                print('Put the 4 .ttf files in a folder named "fonts" next to engine.py.')
                raise SystemExit
            self.add_font(family, font_style, path)

    def header(self):
        if self.background:
            self.set_fill_color(*self.background)
            self.rect(0, 0, self.w, self.h, style="F")


def draw_header(pdf, style, title, artist, key):
    """Title, artist, double rule and the key pill (sitting on the rule)."""
    color = style["header_color"]
    title, artist = sanitize_text(title), sanitize_text(artist)
    margin = pdf.l_margin
    offset = 2.2                                     # the rules and the pill are shifted down a little

    pdf.set_text_color(*color)
    pdf.set_font("FreeSerif", "B", 27)
    pdf.set_xy(0, 16)
    pdf.cell(pdf.w, 12, title, align="C")
    pdf.set_font("FreeSerif", "I", 15)
    pdf.set_text_color(*style["text_color"])
    pdf.set_xy(0, 29)
    pdf.cell(pdf.w, 8, artist, align="C")

    # Double rule: same color, thick on top and thin below
    pdf.set_draw_color(*color)
    pdf.set_line_width(0.6)
    pdf.line(margin, 42 + offset, pdf.w - margin, 42 + offset)
    pdf.set_line_width(0.3)
    pdf.line(margin, 44 + offset, pdf.w - margin, 44 + offset)

    # Key pill, rounded, in the middle of the rules (which stop around it)
    if key:
        center_y, height, font_size = 43 + offset, 10, 12
        pdf.set_font("Helvetica", "B", font_size)
        text = sanitize_text(key)
        text_width = pdf.get_string_width(text)
        width = text_width + height * 1.1
        x = (pdf.w - width) / 2
        r = height / 2
        pdf.set_fill_color(*(style["background"] or (255, 255, 255)))
        pdf.rect(x - 8, center_y - r - 1, width + 16, height + 2, style="F")   # interrupts the rules
        pdf.set_fill_color(*style["pill_color"])
        pdf.ellipse(x, center_y - r, height, height, style="F")
        pdf.ellipse(x + width - height, center_y - r, height, height, style="F")
        pdf.rect(x + r, center_y - r, width - height, height, style="F")
        pdf.set_text_color(*color)
        pdf.text(x + (width - text_width) / 2, center_y + font_size * 0.125, text)

    return 62 + style.get("header_gap", 0)


def create_pdf(pdf_path, style, title, artist, key, lines):
    pdf = PdfDocument(background=style["background"])
    pdf.set_auto_page_break(auto=False)
    pdf.set_margins(18, 15, 18)
    pdf.add_page()
    y = draw_header(pdf, style, title, artist, key)
    usable_width = pdf.w - pdf.l_margin - pdf.r_margin
    page_bottom = pdf.h - 15

    for line in lines:
        # A chord line on its own (the case without lyrics)
        if "raw" in line:
            if y + style["text_line_height"] > page_bottom:
                pdf.add_page()
                y = 20
            pdf.set_font(style["chord_font"], style["chord_style"], style["size"])
            pdf.set_text_color(*style["chord_color"])
            pdf.text(pdf.l_margin, y, sanitize_text(line["raw"]))
            y += style["text_line_height"] + style["line_gap"] / 2
            continue

        text = sanitize_text(line["text"])
        placement = line["chords"]
        height = style["text_line_height"]
        if placement:
            height += style["chord_line_height"]
        if y + height > page_bottom:
            pdf.add_page()
            y = 20

        # If the line is too wide, shrink the font a little for this line
        size = style["size"]
        pdf.set_font(style["font"], style["text_style"], size)
        while pdf.get_string_width(text) > usable_width and size > 8:
            size -= 0.5
            pdf.set_font(style["font"], style["text_style"], size)

        # 1) the chords, placed at the right spot relative to the lyrics
        if placement:
            y += style["chord_line_height"]
            previous_end = pdf.l_margin - 100
            for position, name in placement:
                pdf.set_font(style["font"], style["text_style"], size)
                x = pdf.l_margin + pdf.get_string_width(text[:position])
                pdf.set_font(style["chord_font"], style["chord_style"], size + style.get("chord_size_plus", 0))
                chord_width = pdf.get_string_width(name)
                x = max(x, previous_end + 2.5)        # never two chords stuck together
                if style["highlight"]:
                    pdf.set_fill_color(*style["highlight"])
                    pdf.rect(x - 1, y - size * 0.30, chord_width + 2, size * 0.42, style="F")
                pdf.set_text_color(*style["chord_color"])
                stroke = style.get("chord_stroke", 0)     # 0 = the font's bold; otherwise the text is drawn again, slightly shifted
                pdf.text(x, y, name)
                if stroke:
                    pdf.text(x + stroke, y, name)
                previous_end = x + chord_width

        # 2) the lyrics
        y += style["text_line_height"]
        pdf.set_font(style["font"], style["text_style"], size)
        pdf.set_text_color(*style["text_color"])
        pdf.text(pdf.l_margin, y, text)
        y += style["line_gap"]

    pdf.output(pdf_path)
