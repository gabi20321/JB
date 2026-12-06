from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
EXCEL_PATH = PROJECT_DIR / "Curse.xlsx"

SHEET_TRIPS = "Curse"
SHEET_STOPS = "Opriri"

PERMIS = "PERMIS"
OPERATOR = "OPERATOR"
REFUZAT = "REFUZAT"
DUPLICAT = "DUPLICAT"
WAITING_VALUES = {"pending", None, ""}

DUPLICATE_WINDOW_MIN = 5 #plate-ul vazut din nou in acest interval -> duplicat

MIN_SHARPNESS = 40.0 #varianta Laplacianului pe poza
MIN_PLATE_SHARPNESS = 25.0 # doar pe plate
MIN_BRIGHTNESS = 40
MAX_BRIGHTNESS = 220
MIN_CONTRAST = 25
MIN_PLATE_WIDTH_PX = 50
PLATE_RATIO_RANGE = (2.5, 6.5) #latime-inaltime acceptate pt plate

# cautare zone plate
WORK_WIDTH = 1280 
CROP_HEIGHT = 120
CROP_PAD_X = 0.25
CROP_PAD_Y = 0.45
WHITE_PAD_X = 0.08
WHITE_PAD_Y = 0.15
MAX_REGIONS = 40    #cate regiuni sa fie detectate in prima etapa
MAX_CROPS = 8       #cate crop-uri sa fie trimise la OCR
REFINE_PER_REGION = 2
REFINE_MIN_TEXT = 0.04 # sub detectie text, ignoram zona
TIGHT_RATIO_RANGE = (2.8, 6.5)
GLOBAL_BLOCKS = (31, 61, 121)
GLOBAL_OFFSETS = (-8, -15, -25)
GLOBAL_WIDTH_RANGE = (40, 520)
GLOBAL_MAX = 6

USE_WHITE_REGIONS = True
USE_EASYOCR_REGIONS = True
USE_GLOBAL_REGIONS = True
DETECT_MAG_RATIO = 1.0  # 2.0 era de ~2,6× mai lent la aceeași citire corectă (măsurat pe 20 de cadre din images/)
DETECT_TEXT_THRESHOLD = 0.5
DETECT_LOW_TEXT = 0.3
WHITE_MAX_SATURATION = 90 # saturatie mica si luminozitate mare -> alb
WHITE_MIN_VALUE = 110
WHITE_VALUE_PERCENTILE = 92 # luminozitatea de la care consideram ca e alb 
WHITE_MIN_FILL = 0.45 # cat din zona sa fie alb pentru a fi considerata ca fiind o regiune de interes
WHITE_RATIO_RANGE = (2.5, 7.0)
REGION_RATIO_RANGE = (1.5, 8.0)
REGION_WIDTH_RANGE = (25, 450)

OCR_ALLOWLIST = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
OCR_DECODER = "greedy"
OCR_DOUBLE_READ = False
OCR_MERGE_WIDTH = 1.5
OCR_LANGS = ["en"]
OCR_GPU = None

# validare si potrivire plate Excel
MIN_OCR_CONFIDENCE = 0.6
MIN_AGREEMENT = 0.5 # fractia minima de variante care trb sa fie de acord pentru a fi considerata o citire corecta
MAX_CORRECTIONS = 3 #cate caractere se pot schimba litera cu cifra
INDEL_COST = 1.0 #cost caracter inserat sau sters
SIMILARITY_COST = 2.0 #cost maxim substitutie
POSITION_MIN_SIMILARITY = 0.7 #similaritate minima pentru a considera o potrivire valida
MATCH_MAX_COST = 2.5
MIN_EXACT_SHARE = 0.5 #cel putin jumatate din caractere sa fie identice in ordince pentru a fi considerate potrivite
MAX_INDELS = 1
MATCH_MARGIN = 0.5
MIN_TEXT_LENGTH = 5
AUTO_FUZZY_SUPPORT = 3 # o potrivire fuzzy trebuie sa fie sustinuta de cel putin atatea citiri pentru a fi considerata valida
AUTO_FUZZY_COST = 1.0 # de cel putin atatea variante si are cel mult acest cost
MIN_SUPPORT = 2 # variante distincte sa fie confirmata

PLATE_PATTERNS = ["LLDDLLL", "LDDLLL", "LDDDLLL"] #format
TEMP_DIGITS = (5, 6)
TEMP_PATTERNS = [c + "D" * n for c in ("L", "LL") for n in range(TEMP_DIGITS[0], TEMP_DIGITS[1] + 1)]# numere provizorii

COUNTIES = {"AB", "AR", "AG", "BC", "BH", "BN", "BT", "BV", "BR", "BZ", "CS", "CL",
            "CJ", "CT", "CV", "DB", "DJ", "GL", "GR", "GJ", "HR", "HD", "IL", "IS",
            "IF", "MM", "MH", "MS", "NT", "OT", "PH", "SM", "SJ", "SB", "SV", "TR",
            "TM", "TL", "VS", "VL", "VN", "B"}
FORBIDDEN_LETTERS = {"Q"}
FORBIDDEN_FIRST_LETTER = {"I", "O"}
