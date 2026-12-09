import argparse
import ctypes
import io
import json
import logging
import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import time
import unicodedata
from logging.handlers import RotatingFileHandler
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageFilter, ImageOps
from pdf2image import convert_from_path
from pypdf import PdfReader, PdfWriter
import pytesseract
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

# Reconfigura o encoding padrão de saída para evitar erros charmap no Windows cp1252
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# --- CONFIGURAÇÕES PADRÃO ---
CONFIG_PADRAO = {
    "pasta_base": r"C:\scanner",
    "pasta_destino": "IT asset termos",
    "pasta_revisao": "Termos_Revisao_Manual",
    "caminho_tesseract": r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    "caminho_poppler": r"C:\scanner\poppler-24.02.0\Library\bin",
    "arquivo_log": "organizador.log",
    "extensoes_suportadas": [".pdf", ".png", ".jpg", ".jpeg"],
    "idioma_ocr": "por",
    "dpi_ocr": 200,
    "auto_rotacao": True,
    "confianca_minima_rotacao": 1.5,
    "gerar_pdf_pesquisavel": True,
    "qualidade_jpeg_pdf": 88,
    "timeout_arquivo_pronto_segundos": 20,
    "intervalo_verificacao_arquivo_segundos": 1.0,
    "debounce_segundos": 2.0,
    "intervalo_varredura_seguranca_segundos": 300,
    "tentativas_mover_arquivo": 5,
    "max_tamanho_nome_colaborador": 80,
    "nomes_empresa_bloqueados": [
        "empresa exemplo",
        "empresa exemplo ltda",
        "empresa exemplo distribuicao e logistica ltda",
    ],
    "log_max_bytes": 5 * 1024 * 1024,
    "log_backup_count": 3,
}

MUTEX_NOME = "Local\\OrganizadorScannerITAssetsMutex"
ERROR_ALREADY_EXISTS = 183

MESES_PT = {
    "janeiro": "01",
    "fevereiro": "02",
    "marco": "03",
    "março": "03",
    "abril": "04",
    "maio": "05",
    "junho": "06",
    "julho": "07",
    "agosto": "08",
    "setembro": "09",
    "outubro": "10",
    "novembro": "11",
    "dezembro": "12",
}

PREPOSICOES_PT = {"de", "da", "do", "dos", "das", "e"}
PREFIXOS_REVISAO = ("REVISAR_", "ILEGIVEL_", "NAO_TERMO_")


def resolver_caminho(base: str, caminho: str) -> str:
    """Resolve caminhos relativos à pasta base, preservando caminhos absolutos."""
    if os.path.isabs(caminho):
        return caminho
    return os.path.join(base, caminho)


def carregar_configuracao(caminho_config: Optional[str] = None) -> Dict:
    """Carrega config.json mesclando com valores padrão seguros."""
    config = dict(CONFIG_PADRAO)
    if caminho_config is None:
        caminho_config = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")

    if os.path.exists(caminho_config):
        try:
            with open(caminho_config, "r", encoding="utf-8") as f:
                dados = json.load(f)
            if isinstance(dados, dict):
                config.update(dados)
        except Exception as e:
            print(f"[AVISO] Falha ao ler {caminho_config}, usando padrões: {e}", file=sys.stderr)

    pasta_base = config["pasta_base"]
    config["pasta_destino_abs"] = resolver_caminho(pasta_base, config["pasta_destino"])
    config["pasta_revisao_abs"] = resolver_caminho(pasta_base, config["pasta_revisao"])
    config["arquivo_log_abs"] = resolver_caminho(pasta_base, config["arquivo_log"])
    config["extensoes_tuple"] = tuple(ext.lower() for ext in config["extensoes_suportadas"])
    nomes_bloqueados_raw = config.get("nomes_empresa_bloqueados") or []
    config["nomes_empresa_bloqueados_set"] = {
        unicodedata.normalize("NFKD", str(n)).encode("ASCII", "ignore").decode("ASCII").strip().lower()
        for n in nomes_bloqueados_raw
        if str(n).strip()
    }
    return config


CONFIG = carregar_configuracao()
PASTA_BASE = CONFIG["pasta_base"]
PASTA_DESTINO = CONFIG["pasta_destino_abs"]
PASTA_REVISAO = CONFIG["pasta_revisao_abs"]
CAMINHO_TESSERACT = CONFIG["caminho_tesseract"]
CAMINHO_POPPLER = CONFIG["caminho_poppler"]
ARQUIVO_LOG = CONFIG["arquivo_log_abs"]
EXTENSOES_SUPORTADAS = CONFIG["extensoes_tuple"]
NOMES_EMPRESA_BLOQUEADOS = CONFIG["nomes_empresa_bloqueados_set"]

if os.path.exists(CAMINHO_TESSERACT):
    pytesseract.pytesseract.tesseract_cmd = CAMINHO_TESSERACT


def configurar_logger(arquivo_log: str, max_bytes: int, backup_count: int) -> logging.Logger:
    """Configura logger com rotação em UTF-8 e saída limpa no console."""
    log = logging.getLogger("OrganizadorScanner")
    log.setLevel(logging.INFO)
    if log.handlers:
        return log

    formatter = logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")

    pasta_log = os.path.dirname(arquivo_log)
    if pasta_log and not os.path.exists(pasta_log):
        os.makedirs(pasta_log, exist_ok=True)

    file_handler = RotatingFileHandler(
        arquivo_log, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    log.addHandler(file_handler)

    if sys.stdout:
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setFormatter(formatter)
        log.addHandler(console_handler)

    return log


logger = configurar_logger(ARQUIVO_LOG, CONFIG["log_max_bytes"], CONFIG["log_backup_count"])


class SingleInstanceLock:
    """Garante execução única do serviço usando Named Mutex nativo do Windows."""

    def __init__(self, nome: str = MUTEX_NOME):
        self.nome = nome
        self.handle = None
        self.adquirido = False

    def adquirir(self) -> bool:
        if sys.platform != "win32":
            self.adquirido = True
            return True

        kernel32 = ctypes.windll.kernel32
        kernel32.SetLastError(0)
        handle = kernel32.CreateMutexW(None, False, self.nome)
        ultimo_erro = kernel32.GetLastError()

        if not handle:
            return False

        if ultimo_erro == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return False

        self.handle = handle
        self.adquirido = True
        return True

    def liberar(self) -> None:
        if self.handle and sys.platform == "win32":
            try:
                ctypes.windll.kernel32.CloseHandle(self.handle)
            except Exception:
                pass
            self.handle = None
            self.adquirido = False


def garantir_pastas(config: Dict) -> None:
    """Garante a existência das pastas de destino e revisão."""
    for pasta in (config["pasta_destino_abs"], config["pasta_revisao_abs"]):
        if not os.path.exists(pasta):
            os.makedirs(pasta, exist_ok=True)
            logger.info(f"Diretório criado: {pasta}")


def normalizar_caminho(caminho: str) -> str:
    """Normaliza o caminho no Windows para evitar inconsistências de maiúsculas/minúsculas."""
    return os.path.normcase(os.path.abspath(caminho))


def normalizar_texto_busca(texto: str) -> str:
    """Remove acentos, converte para maiúsculas e colapsa espaços para buscas resilientes."""
    if not texto:
        return ""
    sem_acentos = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    return " ".join(sem_acentos.upper().split())


def aguardar_arquivo_pronto(caminho_arquivo: str, timeout: float = 20, intervalo: float = 1.0) -> bool:
    """
    Aguarda o scanner terminar de gravar e liberar o arquivo.
    Evita abrir arquivos incompletos ou em uso exclusivo.
    """
    inicio = time.time()
    ultimo_tamanho = -1

    while time.time() - inicio < timeout:
        if not os.path.exists(caminho_arquivo):
            return False

        try:
            tamanho_atual = os.path.getsize(caminho_arquivo)
            if tamanho_atual > 0 and tamanho_atual == ultimo_tamanho:
                with open(caminho_arquivo, "rb") as f:
                    f.read(1024)
                return True
            ultimo_tamanho = tamanho_atual
        except (PermissionError, OSError):
            pass

        time.sleep(intervalo)

    try:
        if os.path.exists(caminho_arquivo) and os.path.getsize(caminho_arquivo) > 0:
            with open(caminho_arquivo, "rb") as f:
                f.read(512)
            return True
    except Exception:
        pass

    return False


def detectar_rotacao_imagem(img: Image.Image, confianca_minima: float = 1.5) -> int:
    """Detecta rotação horária necessária (0, 90, 180 ou 270 graus) via Tesseract OSD."""
    try:
        osd = pytesseract.image_to_osd(img, output_type=pytesseract.Output.DICT)
        rotacao = int(osd.get("rotate", 0))
        confianca = float(osd.get("orientation_conf", 0.0))
        if rotacao in (90, 180, 270) and confianca >= confianca_minima:
            return rotacao
    except Exception as e:
        logger.debug(f"OSD indisponível para esta página: {e}")
    return 0


def aplicar_rotacao(img: Image.Image, graus_horarios: int) -> Image.Image:
    """Rotaciona a imagem no sentido horário pelo ângulo indicado."""
    if graus_horarios in (90, 180, 270):
        return img.rotate(-graus_horarios, expand=True)
    return img


def pre_processar_imagem_ocr(img: Image.Image) -> Image.Image:
    """Pré-processamento leve (escala de cinza + autocontraste + nitidez) para fallback de OCR."""
    cinza = ImageOps.grayscale(img)
    contraste = ImageOps.autocontrast(cinza, cutoff=1)
    return contraste.filter(ImageFilter.SHARPEN)


def gerar_pagina_pdf_pesquisavel(
    img: Image.Image, idioma: str, qualidade_jpeg: int = 88
) -> Tuple[bytes, str]:
    """
    Gera 1 página PDF com camada de texto pesquisável via Tesseract usando JPEG compacto
    e retorna (pdf_bytes, texto_extraido_da_camada).
    """
    rgb = img.convert("RGB")
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
            tmp_path = tmp.name
        rgb.save(tmp_path, format="JPEG", quality=qualidade_jpeg, optimize=True)
        pdf_bytes = pytesseract.image_to_pdf_or_hocr(tmp_path, lang=idioma, extension="pdf")
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    texto_pagina = ""
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        if reader.pages:
            texto_pagina = reader.pages[0].extract_text() or ""
    except Exception as e:
        logger.debug(f"Falha ao ler camada de texto do PDF gerado: {e}")

    return pdf_bytes, texto_pagina


def extrair_texto_e_preparar_arquivo(
    caminho_arquivo: str, config: Optional[Dict] = None
) -> Tuple[str, Optional[bytes], Optional[Image.Image], bool]:
    """
    Extrai texto do documento e prepara versão corrigida (auto-rotacionada / PDF pesquisável):
    Retorna: (texto_extraido, pdf_pesquisavel_bytes, imagem_rotacionada, houve_rotacao)
    """
    cfg = config or CONFIG
    extensao = os.path.splitext(caminho_arquivo)[1].lower()
    idioma = cfg["idioma_ocr"]
    auto_rotacao = cfg["auto_rotacao"]
    conf_min = cfg["confianca_minima_rotacao"]
    gerar_pesquisavel = cfg["gerar_pdf_pesquisavel"]
    qualidade_jpeg = cfg["qualidade_jpeg_pdf"]

    # 1. Imagens diretas (.png, .jpg, .jpeg)
    if extensao in (".png", ".jpg", ".jpeg"):
        try:
            with Image.open(caminho_arquivo) as img_orig:
                img = ImageOps.exif_transpose(img_orig).copy()

            houve_rotacao = False
            if auto_rotacao:
                rot = detectar_rotacao_imagem(img, confianca_minima=conf_min)
                if rot:
                    logger.info(f"Auto-rotação aplicada na imagem: {rot}°")
                    img = aplicar_rotacao(img, rot)
                    houve_rotacao = True

            texto = pytesseract.image_to_string(img, lang=idioma) or ""
            if len(texto.strip()) < 40:
                texto_fb = pytesseract.image_to_string(
                    pre_processar_imagem_ocr(img), lang=idioma, config="--psm 6"
                ) or ""
                if len(texto_fb.strip()) > len(texto.strip()):
                    texto = texto_fb

            return texto, None, (img if houve_rotacao else None), houve_rotacao
        except Exception as e:
            logger.error(f"Erro no OCR da imagem '{os.path.basename(caminho_arquivo)}': {e}")
            return "", None, None, False

    # 2. PDFs (.pdf)
    if extensao == ".pdf":
        # 2.1 Tenta texto nativo digital
        texto_nativo = ""
        num_paginas_orig = 0
        try:
            reader = PdfReader(caminho_arquivo)
            num_paginas_orig = len(reader.pages)
            for page in reader.pages[:2]:
                t = page.extract_text()
                if t:
                    texto_nativo += "\n" + t
            if len(texto_nativo.strip()) > 40:
                logger.info("Texto digital nativo detectado no PDF (já pesquisável).")
                return texto_nativo, None, None, False
        except Exception as e:
            logger.debug(f"Não foi possível ler texto nativo: {e}")

        # 2.2 PDF escaneado: converte todas as páginas, auto-rotaciona e gera PDF pesquisável
        try:
            poppler_dir = cfg["caminho_poppler"] if os.path.exists(cfg["caminho_poppler"]) else None
            paginas = convert_from_path(
                caminho_arquivo,
                dpi=cfg["dpi_ocr"],
                poppler_path=poppler_dir,
            )
            if not paginas:
                return "", None, None, False

            textos_paginas: List[str] = []
            writer = PdfWriter() if gerar_pesquisavel else None
            imagens_rotacionadas: List[Image.Image] = []
            houve_rotacao = False

            for idx, pagina in enumerate(paginas, start=1):
                img_corrigida = pagina
                if auto_rotacao:
                    rot = detectar_rotacao_imagem(pagina, confianca_minima=conf_min)
                    if rot:
                        logger.info(f"Auto-rotação aplicada na página {idx}: {rot}°")
                        img_corrigida = aplicar_rotacao(pagina, rot)
                        houve_rotacao = True

                imagens_rotacionadas.append(img_corrigida)
                texto_pag = ""

                if gerar_pesquisavel and writer is not None:
                    pdf_pag_bytes, texto_pag = gerar_pagina_pdf_pesquisavel(
                        img_corrigida, idioma=idioma, qualidade_jpeg=qualidade_jpeg
                    )
                    pag_reader = PdfReader(io.BytesIO(pdf_pag_bytes))
                    for p in pag_reader.pages:
                        writer.add_page(p)
                else:
                    texto_pag = pytesseract.image_to_string(img_corrigida, lang=idioma) or ""

                # Fallback com pré-processamento nas 2 primeiras páginas caso OCR venha fraco
                if idx <= 2 and len(texto_pag.strip()) < 40:
                    texto_fb = pytesseract.image_to_string(
                        pre_processar_imagem_ocr(img_corrigida), lang=idioma, config="--psm 6"
                    ) or ""
                    if len(texto_fb.strip()) > len(texto_pag.strip()):
                        logger.info(f"Fallback de pré-processamento melhorou OCR da página {idx}.")
                        texto_pag = texto_fb

                if texto_pag:
                    textos_paginas.append(texto_pag)

            texto_final = "\n".join(textos_paginas)
            pdf_saida_bytes: Optional[bytes] = None

            if gerar_pesquisavel and writer is not None and len(writer.pages) > 0:
                if num_paginas_orig == 0 or len(writer.pages) == num_paginas_orig:
                    buf = io.BytesIO()
                    writer.write(buf)
                    pdf_saida_bytes = buf.getvalue()
                else:
                    logger.warning(
                        f"Contagem de páginas divergente ({len(writer.pages)} != {num_paginas_orig}); mantendo PDF original."
                    )
            elif houve_rotacao and imagens_rotacionadas:
                buf = io.BytesIO()
                rgb_pages = [im.convert("RGB") for im in imagens_rotacionadas]
                rgb_pages[0].save(buf, format="PDF", save_all=True, append_images=rgb_pages[1:])
                pdf_saida_bytes = buf.getvalue()

            return texto_final, pdf_saida_bytes, None, houve_rotacao
        except Exception as e:
            logger.error(f"Erro durante execução do OCR no PDF: {e}", exc_info=True)
            return "", None, None, False

    return "", None, None, False


def classificar_tipo_termo(texto: str) -> Optional[str]:
    """
    Classifica rigorosamente o documento em 'Entrega' ou 'Devolucao'.
    Retorna None se o documento NÃO for um termo válido de Entrega ou Devolução
    (ex.: Boas-Vindas, Anexo de Evidência de Dano, Ordem de Serviço, etc.).
    """
    if not texto or len(texto.strip()) < 20:
        return None

    texto_norm = normalizar_texto_busca(texto)
    cabecalho = texto_norm[:700]

    # 1. Bloqueio explícito de documentos conhecidos que NÃO são termos de Entrega/Devolução
    bloqueios_cabecalho = (
        "ANEXO: EVIDENCIA DE DANO",
        "EVIDENCIA DE DANO / OCORRENCIA",
        "EVIDENCIA DE DANO",
        "TERMO DE BOAS-VINDAS",
        "TERMO DE BOAS VINDAS",
        "POLITICAS DE USO DA INTERNET",
    )
    if any(b in cabecalho for b in bloqueios_cabecalho):
        return None

    if "DADOS DO CLIENTE" in cabecalho and "RELATO DO CLIENTE" in texto_norm[:1200]:
        return None

    # 2. Identificação prioritária no cabeçalho do termo
    if re.search(r"TERMO\s+DE\s+DEVOLU[CG]AO", cabecalho):
        return "Devolucao"
    if re.search(r"TERMO\s+DE\s+(RESPONSABILIDADE|ENTREGA)", cabecalho):
        return "Entrega"

    # 3. Contingência segura: exige contexto inequívoco de Termo de Ativo de TI
    sinais_termo_ativo = (
        "CONTROLE DE ATIVO DE TI",
        "DETALHES DO EQUIPAMENTO",
        "TERMO IT ASSET",
        "CEDIDO EM COMODATO",
        "CESSANDO MINHA RESPONSABILIDADE",
        "CHECKLIST DE CONFERENCIA",
        "DECLARO QUE RECEBI",
        "DECLARO QUE DEVOLVI",
    )
    if not any(sinal in texto_norm for sinal in sinais_termo_ativo):
        return None

    if any(
        k in texto_norm
        for k in ("TERMO DE DEVOLUCAO", "DECLARO QUE DEVOLVI", "CESSANDO MINHA RESPONSABILIDADE")
    ):
        return "Devolucao"

    if any(
        k in texto_norm
        for k in (
            "TERMO DE RESPONSABILIDADE",
            "TERMO DE ENTREGA",
            "DECLARO QUE RECEBI",
            "TITULO DE EMPRESTIMO",
        )
    ):
        return "Entrega"

    return None


def identificar_tipo_equipamento(texto: str) -> str:
    """
    Identifica o tipo de ativo descrito no termo:
    'Notebook', 'Coletor', 'Celular', 'Tablet', 'Desktop', 'Monitor' ou '' se não identificado.
    """
    if not texto:
        return ""

    texto_norm = normalizar_texto_busca(texto)

    # Isola a seção de detalhes do equipamento para evitar falsos positivos nas cláusulas jurídicas
    bloco_equip = texto_norm
    m_bloco = re.search(
        r"(?:DETALHES DO EQUIPAMENTO|DESCRICAO DO ITEM)(.*?)(?:CONDICOES GERAIS|O MATERIAL FOI CONFERIDO|ASSINATURA DO COLABORADOR|$)",
        texto_norm,
    )
    if m_bloco and len(m_bloco.group(1).strip()) > 10:
        bloco_equip = m_bloco.group(1)

    # Camada 1: Categoria explícita do equipamento (evita confusão entre marcas como Dell Monitor vs Dell Notebook)
    if re.search(r"\b(NOTEBOOK|LAPTOP|ULTRABOOK|MACBOOK|CHROMEBOOK)\b", bloco_equip):
        return "Notebook"
    if re.search(r"\bCOLETOR[A-Z0-9]*\b", bloco_equip):
        return "Coletor"
    if re.search(r"\b(TABLET|IPAD|GALAXY\s+TAB)\b", bloco_equip):
        return "Tablet"
    if re.search(r"\b(DESKTOP|COMPUTADOR|WORKSTATION|ALL[\s\-]IN[\s\-]ONE)\b", bloco_equip):
        return "Desktop"
    if re.search(r"\bMONITOR\b", bloco_equip):
        return "Monitor"
    if re.search(r"\b(CELULAR|SMARTPHONE|IPHONE)\b", bloco_equip):
        return "Celular"

    # Camada 2: Modelos específicos e padrões de patrimônio (quando o termo usa apenas "Equipamento ...")
    if re.search(
        r"\b(INSPIRON|LATITUDE|VOSTRO|XPS|THINKPAD|IDEAPAD|THINKBOOK|"
        r"PROBOOK|ELITEBOOK|PAVILION|ASPIRE|VIVOBOOK|ZENBOOK)\b",
        bloco_equip,
    ) or re.search(r"\bNOTE[\s\-_]?[0-9IOLM]{1,5}\b", bloco_equip):
        return "Notebook"

    if re.search(r"\b(HONEYWELL|EDA[\s\-]?[6G]1K|EDA[\s\-]?5[012]|ZEBRA|MC\d{4}|TC\d{2})\b", bloco_equip):
        return "Coletor"

    if re.search(r"\b(OPTIPLEX|THINKCENTRE|PRODESK|ELITEDESK)\b", bloco_equip):
        return "Desktop"

    if re.search(
        r"\b(GALAXY|SAMSUNG|MOTOROLA|MOTO\s+[EG]\d|E7\s*POWER|REDMI|XIAOMI|POCO|REALME|NOKIA|ZENFONE)\b",
        bloco_equip,
    ):
        return "Celular"

    if "IMEI" in bloco_equip and any(k in bloco_equip for k in ("CHIP", "SIM CARD", "ICCID")):
        return "Celular"

    if re.search(r"\b(DELL|LENOVO|ACER|ASUS)\b", bloco_equip):
        return "Notebook"

    return ""


def limpar_nome(nome_bruto: Optional[str], max_len: int = 80) -> str:
    """
    Higieniza o nome do colaborador:
    - Remove pontuações, números e rótulos residuais do formulário (CPF, CRF, CPE, Cargo, etc.).
    - Aplica capitalização adequada ao português (preposições em minúsculo).
    - Rejeita nomes inválidos ou nomes da própria empresa.
    """
    if not nome_bruto:
        return ""

    nome = " ".join(nome_bruto.split())
    nome = re.sub(r"[\d\.\-\/\:\;\,\*\#\@\|\(\)\[\]_]+", " ", nome)
    nome = re.sub(r"\s*'\s*", "'", nome)

    palavras_ignorar = [
        r"\bCPF\b", r"\bCRF\b", r"\bCPE\b", r"\bRG\b", r"\bCNPJ\b", r"\bCARGO\b",
        r"\bFUN[ÇC][ÃA]O\b", r"\bSETOR\b", r"\bMATRICULA\b", r"\bMATRÍCULA\b",
        r"\bDOCUMENTO\b", r"\bASSINATURA\b", r"\bDATA\b", r"\bNOME\b",
        r"\bCOLABORADOR\b", r"\bTERMO\b", r"\bATIVO\b", r"\bEQUIPAMENTO\b",
        r"\bCELULAR\b", r"\bNOTEBOOK\b", r"\bCOLETOR\b",
    ]
    for termo in palavras_ignorar:
        nome = re.sub(termo, " ", nome, flags=re.IGNORECASE)

    palavras = [p.strip("'") for p in nome.split() if p.strip("'")]
    if not palavras:
        return ""

    palavras_formatadas: List[str] = []
    for idx, palavra in enumerate(palavras):
        lower = palavra.lower()
        if idx > 0 and lower in PREPOSICOES_PT:
            palavras_formatadas.append(lower)
        else:
            palavras_formatadas.append(palavra.capitalize())

    nome_limpo = " ".join(palavras_formatadas).strip()

    # Limita tamanho preservando palavras inteiras
    if len(nome_limpo) > max_len:
        cortado = nome_limpo[:max_len].rsplit(" ", 1)[0].strip()
        nome_limpo = cortado if len(cortado) >= 4 else nome_limpo[:max_len].strip()

    if len(nome_limpo) < 4:
        return ""

    if normalizar_texto_busca(nome_limpo).lower() in NOMES_EMPRESA_BLOQUEADOS:
        return ""

    return nome_limpo


def extrair_nome_colaborador(texto: str, max_len: int = 80) -> str:
    """Extrai e higieniza o nome do colaborador usando busca por linha primeiro e depois linear."""
    if not texto:
        return ""

    delimitador = (
        r"(?=\b(?:CPF|CRF|CPE|RG|CNPJ|Cargo|Fun[çc][ãa]o|Setor|Matr[ií]cula|"
        r"Documento|Data|Ativo|Protocolo)\b|\||$)"
    )

    # Tentativa 1: Linha contendo "Colaborador:" (mais preciso, não vaza para a linha de baixo)
    for linha in texto.splitlines():
        if re.search(r"\bColaborador\b", linha, re.IGNORECASE):
            m = re.search(rf"Colaborador\s*[:\-]?\s*(.+?){delimitador}", linha, re.IGNORECASE)
            if m:
                candidato = limpar_nome(m.group(1), max_len=max_len)
                if candidato:
                    return candidato

    texto_linear = " ".join(texto.split())

    # Tentativa 2: Linear "Colaborador: [Nome] CPF/Cargo/Setor"
    m_a = re.search(rf"Colaborador\s*[:\-]?\s*(.+?){delimitador}", texto_linear, re.IGNORECASE)
    if m_a:
        candidato = limpar_nome(m_a.group(1), max_len=max_len)
        if candidato:
            return candidato

    # Tentativa 3: "Assinatura do Colaborador [Nome]"
    m_b = re.search(
        rf"Assinatura\s+do\s+Colaborador\s*[:\-]?\s*(.+?){delimitador}", texto_linear, re.IGNORECASE
    )
    if m_b:
        candidato = limpar_nome(m_b.group(1), max_len=max_len)
        if candidato:
            return candidato

    # Tentativa 4: Linha iniciando explicitamente por "Nome:" (evita capturar parágrafos soltos)
    for linha in texto.splitlines():
        m_c = re.match(
            rf"^\s*Nome(?:\s+do\s+Colaborador)?\s*[:\-]\s*(.+?){delimitador}", linha, re.IGNORECASE
        )
        if m_c:
            candidato = limpar_nome(m_c.group(1), max_len=max_len)
            if candidato:
                return candidato

    return ""


def extrair_data_termo(texto: str) -> str:
    """Extrai a data do termo no formato YYYY-MM-DD (rodapé por extenso ou cabeçalho DD/MM/AAAA)."""
    if not texto:
        return ""

    # Ex.: "8 de dezembro de 2026"
    m_ext = re.search(
        r"\b(\d{1,2})\s+de\s+(janeiro|fevereiro|mar[çc]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)\s+de\s+(20\d{2})\b",
        texto,
        re.IGNORECASE,
    )
    if m_ext:
        dia = int(m_ext.group(1))
        mes = MESES_PT.get(m_ext.group(2).lower())
        ano = m_ext.group(3)
        if mes and 1 <= dia <= 31:
            return f"{ano}-{mes}-{dia:02d}"

    # Ex.: "23/10/2026"
    m_num = re.search(r"\b(\d{2})/(\d{2})/(20\d{2})\b", texto)
    if m_num:
        dia, mes, ano = int(m_num.group(1)), int(m_num.group(2)), m_num.group(3)
        if 1 <= dia <= 31 and 1 <= mes <= 12:
            return f"{ano}-{mes:02d}-{dia:02d}"

    return ""


def montar_caminho_destino_unico(
    pasta_destino: str,
    tipo_acao: str,
    tipo_equipamento: str,
    nome_limpo: str,
    extensao: str,
    data_termo: str = "",
) -> str:
    """
    Gera nome final no padrão Opção A:
    - '{Tipo} {Equipamento} {Nome}{ext}' (ou '{Tipo} {Nome}{ext}' se equipamento não identificado)
    - Em caso de colisão, tenta adicionar '_YYYY-MM-DD' antes de recorrer a '_HHMMSS'.
    """
    partes = [tipo_acao]
    if tipo_equipamento:
        partes.append(tipo_equipamento)
    partes.append(nome_limpo)

    base = " ".join(partes)
    base = re.sub(r'[\\/*?:"<>|\n\r]', "", base).strip()

    caminho = os.path.join(pasta_destino, f"{base}{extensao}")
    if not os.path.exists(caminho):
        return caminho

    if data_termo:
        caminho_data = os.path.join(pasta_destino, f"{base}_{data_termo}{extensao}")
        if not os.path.exists(caminho_data):
            return caminho_data
        base_colisao = f"{base}_{data_termo}"
    else:
        base_colisao = base

    sufixo_hora = time.strftime("%H%M%S")
    caminho_hora = os.path.join(pasta_destino, f"{base_colisao}_{sufixo_hora}{extensao}")
    if not os.path.exists(caminho_hora):
        return caminho_hora

    contador = 2
    while True:
        candidato = os.path.join(pasta_destino, f"{base_colisao}_{sufixo_hora}_{contador}{extensao}")
        if not os.path.exists(candidato):
            return candidato
        contador += 1


def montar_caminho_revisao_unico(pasta_revisao: str, prefixo: str, nome_original: str) -> str:
    """Gera caminho único na pasta de revisão evitando sobrescritas e prefixos duplicados."""
    nome_base = nome_original
    for p in PREFIXOS_REVISAO:
        if nome_base.upper().startswith(p):
            nome_base = nome_base[len(p):]
            break

    raiz, ext = os.path.splitext(nome_base)
    candidato = os.path.join(pasta_revisao, f"{prefixo}{raiz}{ext}")
    if not os.path.exists(candidato):
        return candidato

    sufixo = time.strftime("%H%M%S")
    candidato_ts = os.path.join(pasta_revisao, f"{prefixo}{raiz}_{sufixo}{ext}")
    if not os.path.exists(candidato_ts):
        return candidato_ts

    contador = 2
    while True:
        cand = os.path.join(pasta_revisao, f"{prefixo}{raiz}_{sufixo}_{contador}{ext}")
        if not os.path.exists(cand):
            return cand
        contador += 1


def remover_arquivo_com_retry(caminho: str, tentativas: int = 5) -> None:
    """Remove o arquivo de origem com retentativas exponenciais leves."""
    for tentativa in range(1, tentativas + 1):
        if not os.path.exists(caminho):
            return
        try:
            os.remove(caminho)
            return
        except PermissionError:
            if tentativa == tentativas:
                raise
            time.sleep(0.5 * tentativa)


def mover_arquivo_com_retry(origem: str, destino: str, tentativas: int = 5) -> bool:
    """Move arquivo com retentativas para lidar com bloqueios momentâneos no Windows."""
    for tentativa in range(1, tentativas + 1):
        if not os.path.exists(origem):
            logger.warning(f"Arquivo de origem não existe mais ao tentar mover: {os.path.basename(origem)}")
            return False
        try:
            shutil.move(origem, destino)
            return True
        except PermissionError:
            if tentativa == tentativas:
                raise
            time.sleep(0.5 * tentativa)
    return False


def salvar_arquivo_processado(
    caminho_origem: str,
    caminho_destino: str,
    pdf_bytes: Optional[bytes] = None,
    imagem_rotacionada: Optional[Image.Image] = None,
    tentativas: int = 5,
) -> bool:
    """
    Salva a versão aprimorada (PDF pesquisável/desvirado ou imagem desvirada) de forma atômica
    e remove o original; caso não haja transformação binária, apenas move o original.
    """
    if not os.path.exists(caminho_origem):
        logger.warning(f"Origem ausente antes de gravar destino: {os.path.basename(caminho_origem)}")
        return False

    if pdf_bytes:
        tmp_destino = f"{caminho_destino}.tmp_save"
        try:
            with open(tmp_destino, "wb") as f:
                f.write(pdf_bytes)
            os.replace(tmp_destino, caminho_destino)
            remover_arquivo_com_retry(caminho_origem, tentativas=tentativas)
            return True
        except Exception as e:
            logger.warning(f"Falha ao gravar PDF pesquisável, movendo original: {e}")
            if os.path.exists(tmp_destino):
                try:
                    os.remove(tmp_destino)
                except OSError:
                    pass
            return mover_arquivo_com_retry(caminho_origem, caminho_destino, tentativas=tentativas)

    if imagem_rotacionada is not None:
        tmp_destino = f"{caminho_destino}.tmp_save"
        ext = os.path.splitext(caminho_destino)[1].lower()
        fmt = "PNG" if ext == ".png" else "JPEG"
        try:
            img_to_save = imagem_rotacionada.convert("RGB") if fmt == "JPEG" else imagem_rotacionada
            img_to_save.save(tmp_destino, format=fmt)
            os.replace(tmp_destino, caminho_destino)
            remover_arquivo_com_retry(caminho_origem, tentativas=tentativas)
            return True
        except Exception as e:
            logger.warning(f"Falha ao gravar imagem rotacionada, movendo original: {e}")
            if os.path.exists(tmp_destino):
                try:
                    os.remove(tmp_destino)
                except OSError:
                    pass
            return mover_arquivo_com_retry(caminho_origem, caminho_destino, tentativas=tentativas)

    return mover_arquivo_com_retry(caminho_origem, caminho_destino, tentativas=tentativas)


def arquivo_elegivel(caminho_arquivo: str, config: Optional[Dict] = None, permitir_revisao: bool = False) -> bool:
    """Verifica se o arquivo deve ser processado pelo organizador."""
    cfg = config or CONFIG
    nome_arquivo = os.path.basename(caminho_arquivo)
    extensao = os.path.splitext(caminho_arquivo)[1].lower()

    if extensao not in cfg["extensoes_tuple"]:
        return False

    if nome_arquivo.startswith("~") or nome_arquivo.startswith("."):
        return False

    caminho_norm = normalizar_caminho(caminho_arquivo)
    if normalizar_caminho(cfg["pasta_destino_abs"]) in caminho_norm:
        return False

    if not permitir_revisao and normalizar_caminho(cfg["pasta_revisao_abs"]) in caminho_norm:
        return False

    return True


def processar_arquivo(
    caminho_arquivo: str, config: Optional[Dict] = None, origem_revisao: bool = False
) -> Optional[str]:
    """
    Processa um arquivo escaneado (.pdf, .png, .jpg, .jpeg):
    - Aguarda liberação do arquivo
    - Executa OCR com auto-rotação e gera PDF pesquisável
    - Valida rigorosamente se é termo de Entrega ou Devolução
    - Detecta o tipo de equipamento (Celular, Notebook, Coletor, etc.)
    - Extrai e higieniza o nome do colaborador
    - Move/salva no destino final ou encaminha para Termos_Revisao_Manual
    """
    cfg = config or CONFIG
    garantir_pastas(cfg)

    if not arquivo_elegivel(caminho_arquivo, cfg, permitir_revisao=origem_revisao):
        return None

    nome_arquivo_original = os.path.basename(caminho_arquivo)
    extensao = os.path.splitext(caminho_arquivo)[1].lower()
    pasta_destino = cfg["pasta_destino_abs"]
    pasta_revisao = cfg["pasta_revisao_abs"]
    tentativas_mover = cfg["tentativas_mover_arquivo"]

    logger.info(f"--- Processando documento: {nome_arquivo_original} ---")

    if not aguardar_arquivo_pronto(
        caminho_arquivo,
        timeout=cfg["timeout_arquivo_pronto_segundos"],
        intervalo=cfg["intervalo_verificacao_arquivo_segundos"],
    ):
        logger.warning(f"Arquivo não pôde ser lido, desapareceu ou ainda está bloqueado: {nome_arquivo_original}")
        return None

    try:
        texto, pdf_pesquisavel, img_rotacionada, houve_rotacao = extrair_texto_e_preparar_arquivo(
            caminho_arquivo, config=cfg
        )

        if not texto or len(texto.strip()) < 10:
            logger.warning(f"[ILEGIVEL] Texto ilegível ou muito curto: {nome_arquivo_original}")
            if origem_revisao:
                return None
            destino_erro = montar_caminho_revisao_unico(pasta_revisao, "ILEGIVEL_", nome_arquivo_original)
            mover_arquivo_com_retry(caminho_arquivo, destino_erro, tentativas=tentativas_mover)
            logger.info(f"[REVISAO] Movido para pasta de revisão: {destino_erro}")
            return destino_erro

        # 1. Validação rigorosa: somente Entrega ou Devolução
        tipo_acao = classificar_tipo_termo(texto)
        if not tipo_acao:
            logger.warning(
                f"[NAO_TERMO] Documento não é Termo de Entrega nem de Devolução: {nome_arquivo_original}"
            )
            if origem_revisao:
                return None
            destino_nao_termo = montar_caminho_revisao_unico(
                pasta_revisao, "NAO_TERMO_", nome_arquivo_original
            )
            mover_arquivo_com_retry(caminho_arquivo, destino_nao_termo, tentativas=tentativas_mover)
            logger.info(f"[REVISAO] Encaminhado como não-termo: {destino_nao_termo}")
            return destino_nao_termo

        # 2. Identificação do equipamento e nome do colaborador
        tipo_equipamento = identificar_tipo_equipamento(texto)
        nome_limpo = extrair_nome_colaborador(texto, max_len=cfg["max_tamanho_nome_colaborador"])
        data_termo = extrair_data_termo(texto)

        logger.info(
            f"Identificado -> Tipo: {tipo_acao} | Equipamento: {tipo_equipamento or 'Nao identificado'} | "
            f"Colaborador: {nome_limpo or 'Nao identificado'} | Rotacionado: {houve_rotacao}"
        )

        if not nome_limpo:
            logger.warning(f"[AVISO] Nome do colaborador não identificado: {nome_arquivo_original}")
            if origem_revisao:
                return None
            destino_revisao = montar_caminho_revisao_unico(pasta_revisao, "REVISAR_", nome_arquivo_original)
            mover_arquivo_com_retry(caminho_arquivo, destino_revisao, tentativas=tentativas_mover)
            logger.info(f"[REVISAO] Movido para pasta de conferência manual: {destino_revisao}")
            return destino_revisao

        caminho_final = montar_caminho_destino_unico(
            pasta_destino=pasta_destino,
            tipo_acao=tipo_acao,
            tipo_equipamento=tipo_equipamento,
            nome_limpo=nome_limpo,
            extensao=extensao,
            data_termo=data_termo,
        )

        salvou = salvar_arquivo_processado(
            caminho_origem=caminho_arquivo,
            caminho_destino=caminho_final,
            pdf_bytes=pdf_pesquisavel,
            imagem_rotacionada=img_rotacionada,
            tentativas=tentativas_mover,
        )

        if salvou:
            extras = []
            if houve_rotacao:
                extras.append("rotacao corrigida")
            if pdf_pesquisavel:
                extras.append("PDF pesquisavel")
            detalhe = f" ({', '.join(extras)})" if extras else ""
            logger.info(f"[SUCESSO] '{nome_arquivo_original}' -> '{os.path.basename(caminho_final)}'{detalhe}")
            logger.info(f"[DESTINO] Localizado em: {pasta_destino}")
            return caminho_final

        return None

    except Exception as e:
        logger.error(f"[ERRO] Falha ao processar '{nome_arquivo_original}': {e}", exc_info=True)
        return None


class ProcessadorFila:
    """Desacopla eventos do Watchdog usando fila FIFO, debounce e varredura periódica."""

    def __init__(self, config: Dict):
        self.config = config
        self.fila: "queue.Queue[str]" = queue.Queue()
        self._lock = threading.Lock()
        self._em_fila = set()
        self._recentes: Dict[str, float] = {}
        self._stop_event = threading.Event()
        self._worker_thread = threading.Thread(target=self._loop_worker, name="WorkerOCR", daemon=True)
        self._sweep_thread = threading.Thread(
            target=self._loop_varredura_periodica, name="VarreduraSeguranca", daemon=True
        )

    def iniciar(self) -> None:
        self._worker_thread.start()
        self._sweep_thread.start()

    def parar(self) -> None:
        self._stop_event.set()
        self._worker_thread.join(timeout=10)
        self._sweep_thread.join(timeout=5)

    def enfileirar(self, caminho_arquivo: str, origem_evento: str = "") -> bool:
        if not arquivo_elegivel(caminho_arquivo, self.config):
            return False

        caminho_norm = normalizar_caminho(caminho_arquivo)
        agora = time.time()
        debounce = self.config["debounce_segundos"]

        with self._lock:
            # Limpa cache antigo de debounce
            if len(self._recentes) > 500:
                limite = agora - max(debounce * 5, 30)
                self._recentes = {k: v for k, v in self._recentes.items() if v >= limite}

            if caminho_norm in self._em_fila:
                return False

            ultimo = self._recentes.get(caminho_norm, 0.0)
            if agora - ultimo < debounce:
                return False

            self._em_fila.add(caminho_norm)
            self.fila.put(caminho_arquivo)

        if origem_evento:
            logger.info(f"Evento {origem_evento} enfileirado: {os.path.basename(caminho_arquivo)}")
        return True

    def varrer_pendentes(self, motivo: str = "inicial") -> int:
        pasta_base = self.config["pasta_base"]
        enfileirados = 0
        try:
            for item in sorted(os.listdir(pasta_base)):
                caminho_item = os.path.join(pasta_base, item)
                if os.path.isfile(caminho_item) and self.enfileirar(caminho_item, origem_evento=f"varredura_{motivo}"):
                    enfileirados += 1
        except Exception as e:
            logger.error(f"Erro durante varredura ({motivo}): {e}")
        return enfileirados

    def _loop_worker(self) -> None:
        while not self._stop_event.is_set():
            try:
                caminho = self.fila.get(timeout=1.0)
            except queue.Empty:
                continue

            caminho_norm = normalizar_caminho(caminho)
            try:
                processar_arquivo(caminho, config=self.config)
            finally:
                with self._lock:
                    self._em_fila.discard(caminho_norm)
                    self._recentes[caminho_norm] = time.time()
                self.fila.task_done()

    def _loop_varredura_periodica(self) -> None:
        intervalo = max(30, int(self.config["intervalo_varredura_seguranca_segundos"]))
        while not self._stop_event.wait(timeout=intervalo):
            qtd = self.varrer_pendentes(motivo="periodica")
            if qtd:
                logger.info(f"Varredura periódica enfileirou {qtd} arquivo(s) pendente(s).")


class Handler(FileSystemEventHandler):
    def __init__(self, processador: ProcessadorFila):
        super().__init__()
        self.processador = processador

    def on_created(self, event):
        if not event.is_directory:
            self.processador.enfileirar(event.src_path, origem_evento="on_created")

    def on_moved(self, event):
        if not event.is_directory:
            self.processador.enfileirar(event.dest_path, origem_evento="on_moved")


def reprocessar_pasta_revisao(config: Optional[Dict] = None) -> Tuple[int, int]:
    """Reprocessa documentos em Termos_Revisao_Manual (ex.: arquivos escaneados de cabeça para baixo)."""
    cfg = config or CONFIG
    garantir_pastas(cfg)
    pasta_revisao = cfg["pasta_revisao_abs"]

    logger.info("=" * 60)
    logger.info(f"[REPROCESSAMENTO] Varrendo pasta de revisão: {pasta_revisao}")
    recuperados = 0
    mantidos = 0

    for item in sorted(os.listdir(pasta_revisao)):
        caminho_item = os.path.join(pasta_revisao, item)
        if not os.path.isfile(caminho_item):
            continue
        ext = os.path.splitext(item)[1].lower()
        if ext not in cfg["extensoes_tuple"]:
            continue

        resultado = processar_arquivo(caminho_item, config=cfg, origem_revisao=True)
        if resultado:
            recuperados += 1
        else:
            mantidos += 1

    logger.info(f"[REPROCESSAMENTO] Concluído -> Recuperados: {recuperados} | Mantidos em revisão: {mantidos}")
    logger.info("=" * 60)
    return recuperados, mantidos


def executar_daemon(config: Dict) -> int:
    """Inicia o robô em modo contínuo protegido por lock de instância única."""
    lock = SingleInstanceLock()
    if not lock.adquirir():
        logger.warning(
            "[INSTANCIA DUPLICADA] Outra instância do OrganizadorScanner já está em execução. Encerrando."
        )
        return 0

    garantir_pastas(config)
    logger.info("=" * 60)
    logger.info("[START] Robô Organizador de Termos ATIVO (Scanner IT Assets v3.0)")
    logger.info(f"Pasta Monitorada: {config['pasta_base']}")
    logger.info(f"Destino dos Termos: {config['pasta_destino_abs']}")
    logger.info(f"Destino para Revisão: {config['pasta_revisao_abs']}")
    logger.info(f"Extensões Suportadas: {', '.join(config['extensoes_tuple'])}")
    logger.info(
        f"Auto-rotação: {config['auto_rotacao']} | PDF Pesquisável: {config['gerar_pdf_pesquisavel']}"
    )
    logger.info("=" * 60)

    processador = ProcessadorFila(config)
    processador.iniciar()

    logger.info("Varrendo arquivos pendentes na pasta raiz...")
    processador.varrer_pendentes(motivo="inicial")

    observer = Observer()
    observer.schedule(Handler(processador), config["pasta_base"], recursive=False)
    observer.start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        logger.info("Encerrando monitoramento por solicitação do usuário...")
    except Exception as e:
        logger.error(f"Erro no loop principal: {e}", exc_info=True)
    finally:
        observer.stop()
        observer.join()
        processador.parar()
        lock.liberar()
        logger.info("Robô finalizado.")

    return 0


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Robô Organizador de Termos de Ativos de TI")
    parser.add_argument(
        "--config",
        dest="config_path",
        default=None,
        help="Caminho alternativo para o arquivo config.json",
    )
    parser.add_argument(
        "--reprocessar-revisao",
        action="store_true",
        help="Reprocessa os arquivos atualmente em Termos_Revisao_Manual e encerra",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    cfg_exec = carregar_configuracao(args.config_path) if args.config_path else CONFIG
    if os.path.exists(cfg_exec["caminho_tesseract"]):
        pytesseract.pytesseract.tesseract_cmd = cfg_exec["caminho_tesseract"]

    if args.reprocessar_revisao:
        reprocessar_pasta_revisao(cfg_exec)
        sys.exit(0)

    sys.exit(executar_daemon(cfg_exec))
