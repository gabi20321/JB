import threading
from dataclasses import dataclass, field

import cv2
import numpy as np

from .config import (MIN_SHARPNESS, MIN_PLATE_SHARPNESS, MIN_BRIGHTNESS, MAX_BRIGHTNESS, MIN_CONTRAST,
                    MIN_PLATE_WIDTH_PX, PLATE_RATIO_RANGE,
                    OCR_ALLOWLIST, OCR_DECODER, OCR_LANGS, OCR_GPU, OCR_DOUBLE_READ, OCR_MERGE_WIDTH,
                    DETECT_MAG_RATIO, DETECT_TEXT_THRESHOLD, DETECT_LOW_TEXT,
                    USE_WHITE_REGIONS, USE_EASYOCR_REGIONS, USE_GLOBAL_REGIONS,
                    WHITE_MAX_SATURATION, WHITE_MIN_VALUE, WHITE_VALUE_PERCENTILE, WHITE_MIN_FILL,
                    WHITE_RATIO_RANGE, GLOBAL_BLOCKS, GLOBAL_OFFSETS,
                    GLOBAL_WIDTH_RANGE, GLOBAL_MAX, REGION_RATIO_RANGE, REGION_WIDTH_RANGE,
                    TIGHT_RATIO_RANGE, REFINE_MIN_TEXT, REFINE_PER_REGION, MAX_REGIONS, MAX_CROPS,
                    WORK_WIDTH, CROP_HEIGHT, CROP_PAD_X, CROP_PAD_Y, WHITE_PAD_X, WHITE_PAD_Y)
from .plate import consensus


@dataclass
class QualityReport:
    sharpness: float
    brightness: float
    contrast: float
    problems: list = field(default_factory=list)


@dataclass
class OcrCandidate:
    text: str
    confidence: float
    bbox: tuple
    variant: str


def _gray(img): #  returneaza imaginea in grayscale, daca e color, altfel returneaza imaginea originala
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img


def _clahe(gray): #aplica CLAHE pe imaginea grayscale pentru a imbunatati contrastul
    return cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4)).apply(gray)


def _box(points):
    xs = [int(p[0]) for p in points]
    ys = [int(p[1]) for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _union(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def _iou(a, b) -> float:
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


def _pad(box, shape, pad_x, pad_y):
    x1, y1, x2, y2 = box
    px, py = int((x2 - x1) * pad_x), int((y2 - y1) * pad_y)
    return max(x1 - px, 0), max(y1 - py, 0), min(x2 + px, shape[1]), min(y2 + py, shape[0])


def _distinct(scored, limit, overlap=0.3): # returneaza o lista de casete distincte, ordonate dupa scor, eliminand casete care se suprapun prea mult
    chosen = []
    for s, b in sorted(scored, key=lambda it: it[0], reverse=True):
        if all(_iou(b, c) < overlap for _, c in chosen):
            chosen.append((s, b))
        if len(chosen) == limit:
            break
    return chosen


def _work(img): # returneaza imaginea redimensionata la WORK_WIDTH, pastrand raportul de aspect, si factorul de scalare
    scale = WORK_WIDTH / img.shape[1]
    if abs(scale - 1.0) < 0.01:
        return img, 1.0
    interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
    return cv2.resize(img, None, fx=scale, fy=scale, interpolation=interp), scale


def check_image(img) -> QualityReport: #claritate(varianta Laplacianului), luminozitate, contrast
    g = _gray(_work(img)[0])
    r = QualityReport(float(cv2.Laplacian(g, cv2.CV_64F).var()), float(g.mean()), float(g.std()))
    if r.sharpness < MIN_SHARPNESS:
        r.problems.append(f"poză neclară ({r.sharpness:.0f})")
    if r.brightness < MIN_BRIGHTNESS:
        r.problems.append(f"poză prea întunecată ({r.brightness:.0f})")
    if r.brightness > MAX_BRIGHTNESS:
        r.problems.append(f"poză supraexpusă ({r.brightness:.0f})")
    if r.contrast < MIN_CONTRAST:
        r.problems.append(f"contrast slab ({r.contrast:.0f})")
    return r


def check_plate_crop(img, bbox) -> list: #verifica zona placutei: mari, raport laturi, claritate
    small, scale = _work(img)
    x1, y1, x2, y2 = (int(round(v * scale)) for v in bbox)
    img = small
    w, h = x2 - x1, y2 - y1
    problems = []
    if w < MIN_PLATE_WIDTH_PX:
        problems.append(f"plăcuță prea mică ({w}px)")
    if h > 0 and not PLATE_RATIO_RANGE[0] <= w / h <= PLATE_RATIO_RANGE[1]:
        problems.append(f"raport laturi neobișnuit ({w / h:.1f})")
    crop = _gray(img)[max(y1, 0):y2, max(x1, 0):x2]
    if crop.size and cv2.Laplacian(crop, cv2.CV_64F).var() < MIN_PLATE_SHARPNESS:
        problems.append("plăcuță neclară")
    return problems


def dehaze(img): #readuce contrastul in ceata sau contraluminca
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(l)
    return cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)


def laplacian_sharpen(img): #accentuarea marginilor folosind operatorul Laplacian
    g = _clahe(_gray(img))
    return cv2.convertScaleAbs(g.astype(np.int16) - cv2.Laplacian(g, cv2.CV_16S, ksize=3))


def binarize(gray): #alb-negru cu threshold adaptiv, apoi morfologie pentru a elimina zgomotul
    b = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 10)
    if b.mean() < 127:
        b = 255 - b
    return cv2.morphologyEx(b, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))


def darken(img): #aplica CLAHE pe imaginea grayscale, apoi gamma corectia pentru a intuneca imaginea
    table = (np.linspace(0, 1, 256) ** 2.2 * 255).astype("uint8")
    return _clahe(cv2.LUT(_gray(img), table))


def variants(img) -> dict:
    lap = laplacian_sharpen(img)
    return {"original": img, "dehaze": dehaze(img), "laplacian": lap,
            "binary": binarize(lap), "darken": darken(img)}


N_VARIANTS = 5


def _plate_like(box) -> bool: #verifica daca o caseta are dimensiuni si raport laturi compatibile cu un plate
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    return h > 0 and REGION_RATIO_RANGE[0] <= w / h <= REGION_RATIO_RANGE[1] \
        and REGION_WIDTH_RANGE[0] <= w <= REGION_WIDTH_RANGE[1]


def _text_density(g) -> float: #fractia de pixeli inchisi pe fond deschis, cat text are zona
    k = max(3, (g.shape[0] // 2) | 1)
    bh = cv2.morphologyEx(g, cv2.MORPH_BLACKHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
    return float((bh > 25).mean())


def _char_count(g) -> int: #numara caracterele dintr-o imagine binarizata
    h = g.shape[0]
    b = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    stats = cv2.connectedComponentsWithStats(b)[2][1:]
    chars = [s for s in stats
             if 0.35 * h <= s[3] <= 0.95 * h and s[2] <= 1.2 * s[3] and s[4] >= 0.15 * s[2] * s[3]]
    if len(chars) < 2:
        return len(chars)
    median = sorted(s[3] for s in chars)[len(chars) // 2]
    return sum(1 for s in chars if abs(s[3] - median) <= 0.25 * median)


def _plate_score(g) -> float: #cate o zona seamana cu un plate: densitate text, numar caractere, dimensiune
    density = _text_density(g)
    if density < REFINE_MIN_TEXT:
        return 0.0
    chars = _char_count(g)
    bonus = 3.0 if 5 <= chars <= 9 else 1.5 if 3 <= chars <= 10 else 0.3
    return density * bonus * (g.shape[0] * g.shape[1]) ** 0.25


def _contour_boxes(mask, ratio, min_w, min_h, min_fill, mode=cv2.RETR_LIST): #conturul casetelor care respecta proportia, marimea minima si gradul de umplere
    out = []
    contours, _ = cv2.findContours(mask, mode, cv2.CHAIN_APPROX_SIMPLE)
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if w >= min_w and h >= min_h and ratio[0] <= w / h <= ratio[1] \
                and cv2.contourArea(c) / (w * h) >= min_fill:
            out.append((x, y, x + w, y + h))
    return out


def white_regions(img) -> list: #pragul se adapteaza la poza
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    s, v = hsv[..., 1], hsv[..., 2]
    threshold = max(int(np.percentile(v, WHITE_VALUE_PERCENTILE)), WHITE_MIN_VALUE)
    mask = ((s < WHITE_MAX_SATURATION) & (v >= threshold)).astype("uint8") * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (7, 3)))
    return _contour_boxes(mask, WHITE_RATIO_RANGE, 1, 6, WHITE_MIN_FILL, cv2.RETR_EXTERNAL)


def easyocr_regions(img) -> list: #detecteaza zonele cu text folosind EasyOCR
    horizontal, free = _get_reader().detect(img, min_size=8, mag_ratio=DETECT_MAG_RATIO,
                                            text_threshold=DETECT_TEXT_THRESHOLD, low_text=DETECT_LOW_TEXT)
    boxes = [(int(x1), int(y1), int(x2), int(y2)) for x1, x2, y1, y2 in horizontal[0]]
    boxes += [_box(poly) for poly in free[0]]
    merged = []
    for b in sorted(boxes, key=lambda b: b[0]): #sortare dupa coordonata x a coltului stanga-sus
        for i, m in enumerate(merged):
            h = max(b[3] - b[1], m[3] - m[1])
            if abs((b[1] + b[3]) / 2 - (m[1] + m[3]) / 2) < 0.5 * h and b[0] - m[2] < 1.2 * h:
                merged[i] = _union([m, b])
                break
        else:
            merged.append(b)
    return merged


def global_regions(img) -> list: #detecteaza zonele cu text folosind threshold adaptiv si morfologie, apoi filtreaza dupa raport laturi si dimensiune
    g = cv2.GaussianBlur(_gray(img), (3, 3), 0)
    scored = []
    for block in GLOBAL_BLOCKS:
        for offset in GLOBAL_OFFSETS:
            m = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, block, offset)
            m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (7, 3)))
            for x1, y1, x2, y2 in _contour_boxes(m, TIGHT_RATIO_RANGE, GLOBAL_WIDTH_RANGE[0], 10, 0.55):
                if x2 - x1 <= GLOBAL_WIDTH_RANGE[1]:
                    score = _plate_score(g[y1:y2, x1:x2])
                    if score > 0:
                        scored.append((score, (x1, y1, x2, y2)))
    return _distinct(scored, GLOBAL_MAX)


def _tight_candidates(g) -> list: #returneaza casetele candidate pentru o zona de plate, folosind mai multe praguri si morfologie
    out = []
    masks = [cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1],
             cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, 51, -5)]
    masks += [((g >= np.percentile(g, p)) * 255).astype("uint8") for p in (75, 90, 97)]
    for m in masks:
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 3)))
        out += _contour_boxes(m, TIGHT_RATIO_RANGE, 25, 6, 0.5)
    for kh in (5, 9):
        bh = cv2.morphologyEx(g, cv2.MORPH_BLACKHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (kh * 3, kh)))
        m = cv2.threshold(bh, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (kh * 4, max(3, kh // 2))))
        for box in _contour_boxes(m, (3.0, 9.0), 20, 5, 0.0, cv2.RETR_EXTERNAL):
            out.append(_pad(box, g.shape, 0.08, 0.35))
    return out


def refine(img, box) -> list:
    X1, Y1, X2, Y2 = _pad(box, img.shape, 0.3, 0.6)
    g = cv2.GaussianBlur(_gray(img[Y1:Y2, X1:X2]), (3, 3), 0)
    scored = []
    for x1, y1, x2, y2 in _tight_candidates(g):
        score = _plate_score(g[y1:y2, x1:x2])
        if score > 0:
            scored.append((score, (X1 + x1, Y1 + y1, X1 + x2, Y1 + y2)))
    return _distinct(scored, REFINE_PER_REGION)


def plate_regions(img) -> list: #readuse in coordonatele pozei originale
    small, scale = _work(img)
    boxes = _find_regions(small)
    if scale == 1.0:
        return boxes
    h, w = img.shape[:2]
    return [(int(x1 / scale), int(y1 / scale), min(int(x2 / scale), w), min(int(y2 / scale), h))
            for x1, y1, x2, y2 in boxes]


def _find_regions(img) -> list: # combina zoneel albe, EasyOCR si global pentru a gasi zone candidate pentru placute
    white = [b for b in white_regions(img) if _plate_like(b)] if USE_WHITE_REGIONS else []
    other = easyocr_regions(img) if USE_EASYOCR_REGIONS else []
    other = sorted((b for b in other if _plate_like(b)), key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True)

    rough = []
    for b in white + other:
        if all(_iou(b, u) < 0.5 for u in rough):
            rough.append(b)

    scored = []
    if USE_GLOBAL_REGIONS:
        scored += [(s, _pad(b, img.shape, WHITE_PAD_X, WHITE_PAD_Y)) for s, b in global_regions(img)]
    for b in rough[:MAX_REGIONS]:
        tight = refine(img, b)
        scored += [(s, _pad(t, img.shape, WHITE_PAD_X, WHITE_PAD_Y)) for s, t in tight]
        if not tight and b in white: #zona alba nerafinata-> se pastreaza cu scor 0 si marime originala, pentru a nu pierde o zona de interes
            scored.append((0.0, _pad(b, img.shape, CROP_PAD_X, CROP_PAD_Y)))
    return [b for _, b in _distinct(scored, MAX_CROPS)]


_reader = None
_reader_lock = threading.Lock()  # preincarcarea din GUI si prima scanare pot rula simultan


def _get_reader():# returneaza un obiect easyocr.Reader, initializat o singura data, cu suport GPU daca e disponibil
    global _reader
    with _reader_lock:
        if _reader is None:
            import easyocr
            gpu = OCR_GPU
            if gpu is None:
                import torch
                gpu = torch.cuda.is_available()
            _reader = easyocr.Reader(OCR_LANGS, gpu=gpu)
    return _reader


def preload(): #preincarca easyocr.Reader intr-un thread separat, pentru a reduce timpul de asteptare la prima scanare
    _get_reader()


def _resize_crop(crop): #marime constanta ca textul sa aiba marime constanta pt OCR
    if crop.shape[0] == 0:
        return crop
    scale = CROP_HEIGHT / crop.shape[0]
    return cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)


def _line(results):# pastreaza randul principal, de la stanga la dreapta
    items = [(_box(p), t, float(c)) for p, t, c in results if t]
    if not items:
        return []
    tallest = max(b[3] - b[1] for b, _, _ in items)
    line = sorted((it for it in items if it[0][3] - it[0][1] >= 0.5 * tallest), key=lambda it: it[0][0])
    return [(t, c) for _, t, c in line]


def _read(reader, image): #citeste imaginea, daca nu detecteaza text recunoaste toata imaginea ca un singur rand
    results = reader.readtext(image, allowlist=OCR_ALLOWLIST, detail=1, decoder=OCR_DECODER,
                              text_threshold=DETECT_TEXT_THRESHOLD, low_text=DETECT_LOW_TEXT)
    if not results:
        results = reader.recognize(image, allowlist=OCR_ALLOWLIST, detail=1, decoder=OCR_DECODER)
    readings = [_line(results)]
    if OCR_DOUBLE_READ:
        readings.append(_line(reader.readtext(image, allowlist=OCR_ALLOWLIST, detail=1,
                                              decoder=OCR_DECODER, width_ths=OCR_MERGE_WIDTH)))
    return readings


def read_text(img) -> list: #returneaza lista de OcrCandidate pentru fiecare zona de plate detectata in imagine
    reader = _get_reader()
    candidates = []
    for box in plate_regions(img):
        x1, y1, x2, y2 = box
        crop = _resize_crop(img[y1:y2, x1:x2])
        if crop.size == 0:
            continue
        texts = []
        for name, v in variants(crop).items():
            for parts in _read(reader, v):
                candidates += [OcrCandidate(t, c, box, name) for t, c in parts]
                if not parts:
                    continue
                text = "".join(t for t, _ in parts)
                conf = min(c for _, c in parts) #textul unit e la fel de sigur ca cel mai slab caracter
                if len(parts) > 1:
                    candidates.append(OcrCandidate(text, conf, box, name))
                texts.append((text, conf))
        voted = consensus(texts)
        if voted:
            candidates.append(OcrCandidate(voted[0], voted[1], box, "consens"))
    return candidates


def read_frames(images) -> list: #citeste toate pozele, 'variant' devine 'cadru:preprocesare', ca sa stie de unde vine
    return [OcrCandidate(c.text, c.confidence, c.bbox, f"{k}:{c.variant}")
            for k, img in enumerate(images) for c in read_text(img)]