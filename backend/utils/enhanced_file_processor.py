# backend/utils/enhanced_file_processor.py
# Enhanced File Processing System
# Supports multiple formats with future-ready architecture for multi-format generation

import logging
import io
import os
import re
import tempfile
from typing import Dict, List, Optional, Union, Any, Tuple
from pathlib import Path
from dataclasses import dataclass
from abc import ABC, abstractmethod
from enum import Enum

logger = logging.getLogger(__name__)


class FileProcessingError(Exception):
    """A file of a supported type that could not be read. The message is the
    reason, worded for the person who asked for the file."""


_ZIP_MAGIC = b"PK\x03\x04"
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
# The stream a password-protected .docx/.xlsx keeps its content in. Its name
# sits in the OLE directory as UTF-16.
_ENCRYPTED_STREAM = "EncryptedPackage".encode("utf-16-le")


def container_kind(file_path: str) -> str:
    """What the first bytes of a file say it is: "zip" (.docx, .xlsx, .xlsb),
    "ole" (the old binary Office formats, and any password-protected Office
    file), "empty", or "other"."""
    with open(file_path, "rb") as f:
        head = f.read(8)
    if not head:
        return "empty"
    if head.startswith(_ZIP_MAGIC):
        return "zip"
    if head.startswith(_OLE_MAGIC):
        return "ole"
    return "other"


def is_encrypted_office_file(file_path: str) -> bool:
    """True for an OLE file that holds an encrypted .docx/.xlsx package."""
    overlap = len(_ENCRYPTED_STREAM) - 1
    tail = b""
    with open(file_path, "rb") as f:
        while True:
            block = f.read(1024 * 1024)
            if not block:
                return False
            if _ENCRYPTED_STREAM in tail + block:
                return True
            tail = block[-overlap:]


def failure_reason(file_path: str, error: BaseException) -> str:
    """Why reading ``file_path`` failed, from the error a format reader raised:
    password-protected, an old binary format, damaged, or a missing package."""
    suffix = Path(file_path).suffix.lower()
    name = type(error).__name__
    text = str(error).strip()
    try:
        kind = container_kind(file_path)
    except OSError:
        kind = "other"
    if kind == "empty":
        return "the file is empty (0 bytes)"
    if isinstance(error, FileProcessingError):
        return text

    if suffix == ".pdf":
        if name == "FileNotDecryptedError" or "not been decrypted" in text:
            return "the PDF is password-protected; its text cannot be read without the password"
        if name == "DependencyError":
            return f"the PDF is encrypted and cannot be opened here: {text}"
        if name in ("PdfReadError", "PdfStreamError", "EmptyFileError", "ParseError"):
            return f"the PDF is damaged or incomplete ({text})"

    if suffix in (".docx", ".doc"):
        if kind == "ole":
            if is_encrypted_office_file(file_path):
                return "the document is password-protected; save a copy without the password to read it"
            return "this is an old-format Word file (.doc); only .docx is read, so save it as .docx"
        if kind != "zip" or name in ("BadZipFile", "PackageNotFoundError", "KeyError"):
            # The reader's own message names the file's full path, so it is not repeated.
            return "the file is not a readable .docx document; it is damaged or another format"

    if suffix in (".pptx", ".pptm", ".ppt", ".epub"):
        if kind == "ole":
            if is_encrypted_office_file(file_path):
                return "the presentation is password-protected; save a copy without the password to read it"
            return "this is an old-format PowerPoint file (.ppt); only .pptx is read, so save it as .pptx"
        if kind != "zip" or name in ("BadZipFile", "PackageNotFoundError", "KeyError"):
            return f"the file is not a readable {'.epub book' if suffix == '.epub' else '.pptx presentation'}; it is damaged or another format"
    if suffix == ".hwp" and kind != "ole":
        return "the file is not a readable .hwp document (version 5); it is damaged or another format"
    if suffix == ".ipynb" and isinstance(error, (ValueError, AttributeError)):
        return "the file is not a readable Jupyter notebook; it is damaged or another format"

    if suffix == ".xml" and name == "ParseError":
        return f"the XML is not well-formed ({text})"
    if suffix == ".svg" and name == "ParseError":
        return f"the SVG is not well-formed XML ({text})"

    if isinstance(error, ImportError):
        return text or "a package needed to read this format is not installed"
    return f"{name}: {text}" if text else name


class FileFormat(Enum):
    """Supported file formats for processing and generation"""
    CSV = "csv"
    PDF = "pdf"
    DOCX = "docx"
    DOC = "doc"
    XML = "xml"
    HTML = "html"
    TXT = "txt"
    MD = "md"
    JSON = "json"
    YAML = "yaml"
    RTF = "rtf"
    ODT = "odt"
    # Phase 2A: Added image formats
    JPG = "jpg"
    JPEG = "jpeg"
    PNG = "png"
    GIF = "gif"
    BMP = "bmp"
    WEBP = "webp"
    SVG = "svg"
    # Phase 2A.2: Added Excel formats
    XLSX = "xlsx"
    XLS = "xls"
    XLSM = "xlsm"
    XLSB = "xlsb"
    PPTX = "pptx"
    EPUB = "epub"
    MBOX = "mbox"
    IPYNB = "ipynb"
    HWP = "hwp"

@dataclass
class FileMetadata:
    """Metadata for processed files"""
    format: FileFormat
    size_bytes: int
    mime_type: str
    encoding: Optional[str] = None
    page_count: Optional[int] = None
    word_count: Optional[int] = None
    author: Optional[str] = None
    title: Optional[str] = None
    created_date: Optional[str] = None
    # Phase 2A: Added image-specific metadata
    image_dimensions: Optional[Tuple[int, int]] = None
    extraction_confidence: Optional[float] = None
    vision_model_used: Optional[str] = None
    # Why no text could be read from the file. The text is then empty: a
    # reason written into the text would be indexed and retrieved as content.
    extraction_error: Optional[str] = None

@dataclass
class ProcessedContent:
    """Container for processed file content and metadata"""
    text_content: str
    metadata: FileMetadata
    structured_data: Optional[Dict] = None
    # Phase 2A: Added extraction results
    extraction_results: Optional[Dict[str, Any]] = None
    # Tables extracted from documents (CSV, DOCX, Excel)
    tables: Optional[List[List[List[str]]]] = None
    # PDF only: the text of each page in order (index 0 is page 1), for callers
    # that need to say which page a passage is on. text_content is these joined.
    page_texts: Optional[List[str]] = None
    # Documents made of slides, chapters, messages or cells: the text of each in
    # order. Indexing makes one document of each part.
    parts: Optional[List[str]] = None

class FileProcessor(ABC):
    """Abstract base class for file processors"""
    
    @abstractmethod
    def can_process(self, file_path: str) -> bool:
        """Check if this processor can handle the given file"""
        pass
    
    @abstractmethod
    def process(self, file_path: str) -> ProcessedContent:
        """Process the file and return structured content"""
        pass
    
    def generate(self, content: str, output_path: str, **kwargs) -> bool:
        """Generate a file in this format (optional capability)"""
        return False

class CSVProcessor(FileProcessor):
    """Enhanced CSV processor with proper structure handling"""
    
    def can_process(self, file_path: str) -> bool:
        return file_path.lower().endswith('.csv')
    
    def process(self, file_path: str) -> ProcessedContent:
        import csv
        
        try:
            with open(file_path, 'r', encoding='utf-8', newline='') as file:
                # Detect CSV dialect
                sample = file.read(8192)
                file.seek(0)
                
                try:
                    dialect = csv.Sniffer().sniff(sample)
                except csv.Error:
                    dialect = csv.excel
                
                reader = csv.reader(file, dialect)
                rows = list(reader)
                
                # Extract headers and data
                headers = rows[0] if rows else []
                data_rows = rows[1:] if len(rows) > 1 else []
                
                # Convert to structured data
                structured_data = {
                    "headers": headers,
                    "rows": data_rows,
                    "total_rows": len(data_rows),
                    "total_columns": len(headers)
                }
                
                # Create text representation
                text_content = "\n".join([",".join(row) for row in rows])
                
                metadata = FileMetadata(
                    format=FileFormat.CSV,
                    size_bytes=os.path.getsize(file_path),
                    word_count=len(text_content.split()),
                    encoding="utf-8",
                    mime_type="text/csv"
                )
                
                return ProcessedContent(
                    text_content=text_content,
                    metadata=metadata,
                    structured_data=structured_data,
                    tables=[rows]  # CSV is essentially one table
                )
                
        except Exception as e:
            logger.error(f"Error processing CSV file {file_path}: {e}")
            raise
    
    def generate(self, content: str, output_path: str, **kwargs) -> bool:
        """Generate CSV file with proper formatting"""
        try:
            from backend.utils.csv_formatter import format_csv_content
            
            # Apply CSV formatting if not already formatted
            formatted_content = format_csv_content(content, kwargs.get('user_prompt', ''))
            
            with open(output_path, 'w', encoding='utf-8', newline='') as file:
                file.write(formatted_content)
            
            logger.info(f"Generated CSV file: {output_path}")
            return True
            
        except Exception as e:
            logger.error(f"Error generating CSV file {output_path}: {e}")
            return False

_BLOCKS = (
    ("heading", re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")),
    ("check", re.compile(r"^\s*(?:[-*+]\s+)?\[([ xX])\]\s+(.+)$")),
    ("bullet", re.compile(r"^(\s*)[-*+\u2022]\s+(.+)$")),
    ("number", re.compile(r"^\s*(\d{1,3})[.)]\s+(.+)$")),
)


_TABLE_ROW = re.compile(r"\s*\|.*\|\s*")
_TABLE_RULE = re.compile(r"\s*\|?(?:\s*:?-{2,}:?\s*\|)*\s*:?-{2,}:?\s*\|?\s*")


def _text_blocks(content: str) -> List[Tuple[str, str, Any]]:
    """Text with Markdown marks as (kind, mark, words), one per line. Kinds: heading (mark is its level), check
    (x or a space), bullet, number (the number), rule, text, and table, whose words are its rows of cells."""
    blocks = []
    for line in content.split("\n"):
        if not line.strip():
            blocks.append(("", "", ""))
            continue
        if _TABLE_ROW.fullmatch(line):
            if blocks and blocks[-1][0] == "table":
                if not _TABLE_RULE.fullmatch(line):
                    blocks[-1][2].append(_cells(line))
            else:
                blocks.append(("table", "", [_cells(line)]))
            continue
        if re.fullmatch(r"\s*([-*_])(?:\s*\1){2,}\s*", line):
            blocks.append(("rule", "", ""))
            continue
        for kind, pattern in _BLOCKS:
            m = pattern.match(line)
            if m:
                mark = str(len(m.group(1))) if kind == "heading" else m.group(1)
                blocks.append((kind, mark, m.group(2)))
                break
        else:
            blocks.append(("text", "", line.strip()))
    return [block for block in blocks if block[0]]


def _cells(line: str) -> List[str]:
    return [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", line.strip()[1:-1])]


def _link_words(m) -> str:
    """A link as its words and address, a picture as its description."""
    shown, address = m.group(2), m.group(3)
    return shown if m.group(1) or not shown or shown in address else f"{shown} ({address})"


def _bold_runs(words: str) -> List[Tuple[str, bool]]:
    """(text, bold) pieces of a line; links keep their address and the other inline marks are left out."""
    words = re.sub(r"(!?)\[([^\]]*)\]\(([^)\s]+)[^)]*\)", _link_words, words)
    runs = []
    for i, piece in enumerate(re.split(r"\*\*(.+?)\*\*", words)):
        piece = re.sub(r"`([^`]*)`", r"\1", piece)
        piece = re.sub(r"(?<![\w*])\*(?=\S)([^*]+?)(?<=\S)\*(?![\w*])", r"\1", piece)
        piece = re.sub(r"(?<!\w)_(?=\S)([^_]+?)(?<=\S)_(?!\w)", r"\1", piece)
        if piece:
            runs.append((piece, i % 2 == 1))
    return runs


def _letter_paper() -> bool:
    """Whether this computer's region prints on US Letter; the rest of the world prints on A4."""
    region = next((os.environ[k] for k in ("LC_ALL", "LC_PAPER", "LANG") if os.environ.get(k)), "")
    return region.split(".")[0].rpartition("_")[2] in {"US", "CA", "MX", "PH", "CL", "CO", "VE", "GT", "PR"}


# (regular, bold) fonts with the letters of most alphabets, by where Linux, macOS and Windows keep them.
_PDF_FONTS = (
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf", "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/TTF/DejaVuSans.ttf", "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("Vera.ttf", "VeraBd.ttf"),  # comes with reportlab: Western European letters only
)
# Fonts every PDF reader supplies itself, by the letters that call for them.
_PDF_READER_FONTS = (("[\uac00-\ud7af]", "HYGothic-Medium"), ("[\u3040-\u30ff]", "HeiseiKakuGo-W5"),
                     ("[\u4e00-\u9fff]", "STSong-Light"))


def _pdf_fonts(content: str):
    """(regular font, bold font, whether the regular one has a character) for a document's text."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfbase.ttfonts import TTFError, TTFont

    for letters, name in _PDF_READER_FONTS:
        if re.search(letters, content):
            pdfmetrics.registerFont(UnicodeCIDFont(name))
            return name, name, lambda char: ord(char) < 0x10000 and char not in "\u2610\u2611"
    for regular, bold in _PDF_FONTS:
        try:
            font = TTFont("Guaardvark-Text", regular)
            pdfmetrics.registerFont(font)
            pdfmetrics.registerFont(TTFont("Guaardvark-Text-Bold", bold))
        except (TTFError, OSError):
            continue
        return "Guaardvark-Text", "Guaardvark-Text-Bold", lambda char: ord(char) in font.face.charToGlyph
    return "Helvetica", "Helvetica-Bold", lambda char: ord(char) < 256


class PDFProcessor(FileProcessor):
    """Enhanced PDF processor with extraction capabilities"""
    
    def can_process(self, file_path: str) -> bool:
        return file_path.lower().endswith('.pdf')
    
    def process(self, file_path: str) -> ProcessedContent:
        try:
            import pypdf

            with open(file_path, 'rb') as file:
                pdf_reader = pypdf.PdfReader(file)
                
                # Extract metadata
                metadata_dict = pdf_reader.metadata or {}
                page_count = len(pdf_reader.pages)
                
                # Extract text from all pages
                page_texts = [page.extract_text() for page in pdf_reader.pages]
                text_content = "".join(text + "\n" for text in page_texts)
                
                metadata = FileMetadata(
                    format=FileFormat.PDF,
                    size_bytes=os.path.getsize(file_path),
                    page_count=page_count,
                    word_count=len(text_content.split()),
                    author=metadata_dict.get("/Author"),
                    title=metadata_dict.get("/Title"),
                    created_date=str(metadata_dict.get("/CreationDate", "")),
                    mime_type="application/pdf"
                )
                
                return ProcessedContent(
                    text_content=text_content.strip(),
                    metadata=metadata,
                    page_texts=page_texts,
                )
                
        except ImportError:
            logger.error("pypdf library not available for PDF processing")
            raise ImportError("pypdf library required for PDF processing")
        except Exception as e:
            logger.error(f"Error processing PDF file {file_path}: {e}")
            raise
    
    def generate(self, content: str, output_path: str, **kwargs) -> bool:
        """Write text with Markdown marks as a PDF: headings, lists, check boxes, tables, bold and paragraphs."""
        try:
            from xml.sax.saxutils import escape
            from reportlab.lib import colors
            from reportlab.lib.pagesizes import A4, LETTER
            from reportlab.lib.styles import ParagraphStyle
            from reportlab.lib.units import mm
            from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

            regular, bold, has = _pdf_fonts(content)

            def words(text: str) -> str:
                # A character the font has no shape for (an emoji) would print as an empty box.
                runs = [("".join(c for c in piece if has(c)), strong) for piece, strong in _bold_runs(text)]
                return "".join(f'<font name="{bold}">{escape(piece)}</font>' if strong else escape(piece)
                               for piece, strong in runs)

            text = ParagraphStyle("text", fontName=regular, fontSize=10.5, leading=15, spaceAfter=6)
            item = ParagraphStyle("item", parent=text, leftIndent=7 * mm, bulletIndent=1.5 * mm, spaceAfter=3,
                                  bulletFontName=regular)
            cell = ParagraphStyle("cell", parent=text, fontSize=9.5, leading=12.5, spaceAfter=0)
            page = LETTER if _letter_paper() else A4
            width = page[0] - 44 * mm
            story = []
            for kind, mark, line in _text_blocks(content):
                if kind == "rule":
                    story.append(HRFlowable(width="100%", thickness=0.5, spaceBefore=4, spaceAfter=8))
                elif kind == "heading":
                    size = {1: 18, 2: 14.5, 3: 12.5}.get(int(mark), 11)
                    story.append(Paragraph(words(line), ParagraphStyle(
                        f"h{mark}", parent=text, fontName=bold, fontSize=size, leading=size * 1.25,
                        spaceBefore=size * 0.5, spaceAfter=size * 0.4, keepWithNext=1)))
                elif kind == "table":
                    columns = max(map(len, line))
                    rows = [[Paragraph(words(f"**{c}**" if n == 0 and c and "**" not in c else c), cell)
                             for c in row + [""] * (columns - len(row))] for n, row in enumerate(line)]
                    story += [Table(rows, colWidths=[width / columns] * columns, repeatRows=1, style=TableStyle([
                        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP")])),
                        Spacer(1, 8)]
                elif kind == "text":
                    story.append(Paragraph(words(line), text))
                else:
                    boxes = ("\u2611", "\u2610") if has("\u2610") else ("[x]", "[ ]")
                    sign = {"bullet": "\u2022", "number": f"{mark}."}.get(kind) or boxes[mark == " "]
                    story.append(Paragraph(words(line), item, bulletText=sign))
            if not story:
                logger.error(f"No text for PDF file {output_path}")
                return False
            title = os.path.splitext(os.path.basename(output_path))[0].replace("_", " ")
            SimpleDocTemplate(output_path, pagesize=page, title=title, leftMargin=22 * mm, rightMargin=22 * mm,
                              topMargin=20 * mm, bottomMargin=20 * mm).build(story)
            logger.info(f"Generated PDF file: {output_path}")
            return True

        except ImportError:
            logger.error("reportlab library not available for PDF generation")
            return False
        except Exception as e:
            logger.error(f"Error generating PDF file {output_path}: {e}")
            return False

class DOCXProcessor(FileProcessor):
    """DOCX processor with table and formatting support"""
    
    def can_process(self, file_path: str) -> bool:
        return file_path.lower().endswith(('.docx', '.doc'))
    
    def process(self, file_path: str) -> ProcessedContent:
        try:
            import docx
            
            # Open the document
            doc = docx.Document(file_path)
            
            # Extract text content
            text_content = ""
            tables = []
            
            # Process paragraphs
            for paragraph in doc.paragraphs:
                text_content += paragraph.text + "\n"
            
            # Process tables
            for table in doc.tables:
                table_data = []
                for row in table.rows:
                    row_data = [cell.text.strip() for cell in row.cells]
                    table_data.append(row_data)
                tables.append(table_data)
                
                # Add table content to text
                for row in table_data:
                    text_content += "\t".join(row) + "\n"
            
            # Extract document properties
            core_props = doc.core_properties
            
            metadata = FileMetadata(
                format=FileFormat.DOCX,
                size_bytes=os.path.getsize(file_path),
                word_count=len(text_content.split()),
                author=core_props.author,
                title=core_props.title,
                created_date=str(core_props.created) if core_props.created else None,
                mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            )
            
            return ProcessedContent(
                text_content=text_content.strip(),
                metadata=metadata,
                tables=tables
            )
            
        except ImportError:
            logger.error("python-docx library not available for DOCX processing")
            raise ImportError("python-docx library required for DOCX processing")
        except Exception as e:
            logger.error(f"Error processing DOCX file {file_path}: {e}")
            raise
    
    def generate(self, content: str, output_path: str, **kwargs) -> bool:
        """Write text with Markdown marks as a Word file: headings, lists, check boxes, tables, bold and paragraphs."""
        try:
            import docx
            from docx.shared import Cm

            def write(paragraph, words, strong_all=False):
                for piece, strong in _bold_runs(words):
                    paragraph.add_run(piece).bold = strong or strong_all or None

            doc = docx.Document()
            for kind, mark, line in _text_blocks(content):
                if kind == "table":
                    table = doc.add_table(rows=len(line), cols=max(map(len, line)), style="Table Grid")
                    for n, row in enumerate(line):
                        for column, words in enumerate(row):
                            write(table.cell(n, column).paragraphs[0], words, strong_all=n == 0)
                    doc.add_paragraph()
                    continue
                if kind == "heading":
                    paragraph = doc.add_heading(level=int(mark))
                else:
                    paragraph = doc.add_paragraph(style="List Bullet" if kind == "bullet" else None)
                if kind == "check":
                    paragraph.add_run("\u2610 " if mark == " " else "\u2611 ")
                if kind == "number":
                    # The number as written: Word's own numbering would carry on from the list before.
                    paragraph.paragraph_format.left_indent = Cm(1.0)
                    paragraph.paragraph_format.first_line_indent = Cm(-0.7)
                    paragraph.paragraph_format.tab_stops.add_tab_stop(Cm(1.0))
                    paragraph.add_run(f"{mark}.\t")
                write(paragraph, line)

            doc.save(output_path)
            logger.info(f"Generated DOCX file: {output_path}")
            return True
            
        except ImportError:
            logger.error("python-docx library not available for DOCX generation")
            return False
        except Exception as e:
            logger.error(f"Error generating DOCX file {output_path}: {e}")
            return False

class XMLProcessor(FileProcessor):
    """Enhanced XML processor with structured data extraction"""
    
    def can_process(self, file_path: str) -> bool:
        return file_path.lower().endswith('.xml')
    
    def process(self, file_path: str) -> ProcessedContent:
        try:
            import xml.etree.ElementTree as ET
            
            tree = ET.parse(file_path)
            root = tree.getroot()
            
            # Extract text content
            # One space between element texts, so words from adjacent elements stay apart.
            text_content = " ".join(t.strip() for t in root.itertext() if t.strip())
            
            # Create structured representation
            structured_data = self._element_to_dict(root)
            
            metadata = FileMetadata(
                format=FileFormat.XML,
                size_bytes=os.path.getsize(file_path),
                word_count=len(text_content.split()),
                encoding="utf-8",
                mime_type="application/xml"
            )
            
            return ProcessedContent(
                text_content=text_content.strip(),
                metadata=metadata,
                structured_data=structured_data
            )
            
        except Exception as e:
            logger.error(f"Error processing XML file {file_path}: {e}")
            raise
    
    def _element_to_dict(self, element):
        """Convert XML element to dictionary"""
        result = {}
        
        # Add attributes
        if element.attrib:
            result['@attributes'] = element.attrib
        
        # Add text content
        if element.text and element.text.strip():
            if len(element) == 0:
                return element.text.strip()
            result['#text'] = element.text.strip()
        
        # Add child elements
        for child in element:
            child_data = self._element_to_dict(child)
            if child.tag in result:
                if not isinstance(result[child.tag], list):
                    result[child.tag] = [result[child.tag]]
                result[child.tag].append(child_data)
            else:
                result[child.tag] = child_data
        
        return result
    
    def generate(self, content: str, output_path: str, **kwargs) -> bool:
        """Generate XML file with proper formatting"""
        try:
            # If content is already XML, save as-is
            # Otherwise, wrap in basic XML structure
            if not content.strip().startswith('<?xml'):
                content = f'<?xml version="1.0" encoding="UTF-8"?>\n<root>\n{content}\n</root>'
            
            with open(output_path, 'w', encoding='utf-8') as file:
                file.write(content)
            
            logger.info(f"Generated XML file: {output_path}")
            return True
            
        except Exception as e:
            logger.error(f"Error generating XML file {output_path}: {e}")
            return False

class SVGProcessor(FileProcessor):
    """SVG is XML: its words are in title, desc and text elements. The vision
    models OCR uses take raster images only, so an SVG is read as XML."""

    _TEXT_TAGS = {"title", "desc", "text"}

    def can_process(self, file_path: str) -> bool:
        return file_path.lower().endswith('.svg')

    def process(self, file_path: str) -> ProcessedContent:
        import xml.etree.ElementTree as ET

        root = ET.parse(file_path).getroot()
        lines = []
        title = None
        for element in root.iter():
            tag = element.tag.rsplit("}", 1)[-1] if isinstance(element.tag, str) else ""
            if tag not in self._TEXT_TAGS:
                continue
            # itertext covers tspan and textPath children; whitespace collapsed.
            text = " ".join("".join(element.itertext()).split())
            if not text:
                continue
            if tag == "title" and title is None:
                title = text
            lines.append(text)
        text_content = "\n".join(lines)
        metadata = FileMetadata(
            format=FileFormat.SVG,
            size_bytes=os.path.getsize(file_path),
            mime_type="image/svg+xml",
            encoding="utf-8",
            word_count=len(text_content.split()),
            title=title,
        )
        return ProcessedContent(text_content=text_content, metadata=metadata)

class ImageProcessor(FileProcessor):
    """Enhanced image processor with OCR capabilities - Phase 2A.1"""
    
    def __init__(self):
        # Import here to avoid circular dependencies
        self.service_available = False
        self.image_extractor = None
        
        try:
            from backend.services.image_content_service import image_extractor
            self.image_extractor = image_extractor
            self.service_available = True
            logger.debug("Image content service loaded successfully")
        except ImportError as e:
            logger.warning(f"Image content service not available: {e}")
            logger.info("Image files will be processed with basic descriptions only")
    
    def can_process(self, file_path: str) -> bool:
        """Check if file is a supported image format"""
        # Basic format check even without service; .svg goes to SVGProcessor.
        image_extensions = {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp'}
        return Path(file_path).suffix.lower() in image_extensions
    
    def process(self, file_path: str) -> ProcessedContent:
        """Process image file and extract text content using vision model"""
        try:
            # Get basic file info
            file_size = os.path.getsize(file_path)
            file_ext = Path(file_path).suffix.lower().replace('.', '')
            
            # Try to get image dimensions (basic check)
            image_dimensions = None
            try:
                from PIL import Image
                with Image.open(file_path) as img:
                    image_dimensions = img.size
            except Exception as e:
                logger.debug(f"Could not get image dimensions for {file_path}: {e}")
            
            # Determine file format enum
            format_map = {
                'jpg': FileFormat.JPG,
                'jpeg': FileFormat.JPEG,
                'png': FileFormat.PNG,
                'gif': FileFormat.GIF,
                'bmp': FileFormat.BMP,
                'webp': FileFormat.WEBP,
                'svg': FileFormat.SVG
            }
            file_format = format_map.get(file_ext, FileFormat.JPG)  # Default fallback
            
            # Initialize default metadata
            metadata = FileMetadata(
                format=file_format,
                size_bytes=file_size,
                mime_type=f"image/{file_ext}",
                image_dimensions=image_dimensions
            )
            
            text_content = ""
            extraction_result = None
            
            # Try OCR extraction if service is available
            if self.service_available and self.image_extractor:
                try:
                    extraction_result = self.image_extractor.extract_text_from_image(file_path)
                    
                    if extraction_result.get('success'):
                        text_content = extraction_result.get('text_content', '')
                        
                        # Update metadata with extraction info
                        metadata.extraction_confidence = extraction_result.get('confidence', 0.0)
                        metadata.vision_model_used = extraction_result.get('model_used')
                        metadata.word_count = len(text_content.split()) if text_content else 0
                        
                        # If no text was extracted, create a basic description
                        if not text_content:
                            text_content = f"Image file: {Path(file_path).name} (no text content detected through OCR)"
                        else:
                            logger.info(f"Successfully extracted {len(text_content)} characters from {file_path}")
                    else:
                        error_msg = extraction_result.get('error') or 'Unknown error'
                        text_content = ""
                        metadata.word_count = 0
                        metadata.extraction_error = f"OCR extraction failed: {error_msg}"
                        logger.warning(f"Image extraction failed for {file_path}: {error_msg}")

                except Exception as e:
                    logger.error(f"Error during OCR extraction for {file_path}: {e}")
                    text_content = ""
                    metadata.word_count = 0
                    metadata.extraction_error = f"OCR processing error: {e}"
            else:
                text_content = ""
                metadata.word_count = 0
                metadata.extraction_error = "OCR service not available"
                logger.debug(f"Processed image {file_path} without OCR - service not available")
            
            return ProcessedContent(
                text_content=text_content,
                metadata=metadata,
                extraction_results=extraction_result
            )
            
        except Exception as e:
            logger.error(f"Error processing image file {file_path}: {e}")
            metadata = FileMetadata(
                format=FileFormat.JPG,  # Default
                size_bytes=0,
                mime_type="image/unknown",
                word_count=0,
                extraction_error=f"processing error: {e}",
            )
            return ProcessedContent(
                text_content="",
                metadata=metadata
            )

class ExcelProcessor(FileProcessor):
    """Enhanced Excel processor with structured data extraction and formatting"""
    
    def __init__(self):
        # Import here to avoid circular dependencies
        self.service_available = False
        self.excel_extractor = None
        
        try:
            from backend.services.excel_content_service import excel_extractor
            self.excel_extractor = excel_extractor
            self.service_available = True
            logger.debug("Excel content service loaded successfully")
        except ImportError as e:
            logger.warning(f"Excel content service not available: {e}")
            logger.info("Excel files will be processed with basic descriptions only")
    
    def can_process(self, file_path: str) -> bool:
        """Check if file is a supported Excel format"""
        excel_extensions = {'.xlsx', '.xls', '.xlsm', '.xlsb'}
        return Path(file_path).suffix.lower() in excel_extensions
    
    def process(self, file_path: str) -> ProcessedContent:
        """Process Excel file and extract structured data"""
        try:
            if not self.service_available or not self.excel_extractor:
                raise ImportError("Excel content service not available for processing")
            
            # Get basic file info
            file_size = os.path.getsize(file_path)
            file_ext = Path(file_path).suffix.lower().replace('.', '')
            
            # Determine file format enum
            format_map = {
                'xlsx': FileFormat.XLSX,
                'xls': FileFormat.XLS,
                'xlsm': FileFormat.XLSM,
                'xlsb': FileFormat.XLSB
            }
            file_format = format_map.get(file_ext, FileFormat.XLSX) # Default fallback
            
            # Initialize default metadata
            metadata = FileMetadata(
                format=file_format,
                size_bytes=file_size,
                mime_type=f"application/{file_ext}",
                word_count=0 # Will be updated by service
            )
            
            # Extract structured data
            extraction_result = self.excel_extractor.extract_excel_content(file_path)
            structured_data = None
            
            if extraction_result.get('success'):
                structured_data = extraction_result.get('structured_data')
                text_content = extraction_result.get('text_content', '')
                
                # Update metadata with extraction info
                metadata.word_count = len(text_content.split()) if text_content else 0
                metadata.extraction_confidence = extraction_result.get('confidence', 0.0)
                metadata.vision_model_used = extraction_result.get('model_used')
                
                logger.info(f"Successfully extracted Excel content from {file_path}")
            else:
                # The reason goes in metadata only; in the text it would be
                # chunked, embedded and retrieved as the workbook's content.
                error_msg = extraction_result.get('error') or 'Unknown error'
                text_content = ""
                metadata.word_count = 0
                metadata.extraction_error = f"Excel extraction failed: {error_msg}"
                logger.warning(f"Excel extraction failed for {file_path}: {error_msg}")
                
            return ProcessedContent(
                text_content=text_content,
                metadata=metadata,
                structured_data=structured_data,
                extraction_results=extraction_result
            )
            
        except ImportError:
            logger.error("Excel content service not available for Excel processing")
            raise ImportError("Excel content service required for Excel processing")
        except Exception as e:
            logger.error(f"Error processing Excel file {file_path}: {e}")
            raise
    
    def generate(self, content: str, output_path: str, **kwargs) -> bool:
        """Generate Excel file (requires additional libraries)"""
        try:
            # For now, return False - Excel generation requires openpyxl or similar
            logger.warning("Excel generation not implemented - requires additional libraries")
            return False
            
        except Exception as e:
            logger.error(f"Error generating Excel file {output_path}: {e}")
            return False

class PartedProcessor(FileProcessor):
    """A document made of parts (slides, chapters, messages, notebook cells).
    Subclasses name their format and return the text of each part in order."""

    format: FileFormat
    suffixes: Tuple[str, ...] = ()
    mime_type = "application/octet-stream"
    # Heads each part in the joined text, so a reader can say which one it means.
    part_name: Optional[str] = None

    def can_process(self, file_path: str) -> bool:
        return file_path.lower().endswith(self.suffixes)

    def read_parts(self, file_path: str) -> Tuple[List[str], Dict[str, Any]]:
        """The text of each part, and FileMetadata fields such as the title."""
        raise NotImplementedError

    def process(self, file_path: str) -> ProcessedContent:
        parts, fields = self.read_parts(file_path)
        parts = [part.strip() for part in parts]
        headed = [
            f"[{self.part_name} {number} of {len(parts)}]\n{part}" if self.part_name else part
            for number, part in enumerate(parts, 1) if part
        ]
        text = "\n\n".join(headed)
        return ProcessedContent(
            text_content=text,
            metadata=FileMetadata(
                format=self.format,
                size_bytes=os.path.getsize(file_path),
                mime_type=self.mime_type,
                word_count=sum(len(part.split()) for part in parts),
                **fields,
            ),
            parts=parts,
        )


class PPTXProcessor(PartedProcessor):
    """PowerPoint: the text, tables, chart data and speaker notes of each slide"""

    format = FileFormat.PPTX
    suffixes = (".pptx", ".pptm", ".ppt")
    mime_type = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    part_name = "Slide"

    def read_parts(self, file_path: str) -> Tuple[List[str], Dict[str, Any]]:
        from pptx import Presentation

        # Opened here because python-pptx picks its error by the path's suffix.
        with open(file_path, "rb") as f:
            deck = Presentation(f)
        slides = [self._slide_text(slide) for slide in deck.slides]
        properties = deck.core_properties
        return slides, {
            "page_count": len(slides),
            "author": properties.author or None,
            "title": properties.title or None,
        }

    def _slide_text(self, slide) -> str:
        lines = self._shape_lines(slide.shapes)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                lines.append(f"Notes: {notes}")
        return "\n".join(lines)

    def _shape_lines(self, shapes) -> List[str]:
        lines: List[str] = []
        for shape in shapes:
            if hasattr(shape, "shapes"):
                lines.extend(self._shape_lines(shape.shapes))
            elif getattr(shape, "has_table", False):
                lines.extend("\t".join(cell.text.strip() for cell in row.cells) for row in shape.table.rows)
            elif getattr(shape, "has_chart", False):
                lines.extend(self._chart_lines(shape.chart))
            elif shape.has_text_frame and shape.text_frame.text.strip():
                lines.append(shape.text_frame.text.strip())
        return lines

    @staticmethod
    def _chart_lines(chart) -> List[str]:
        lines = []
        if chart.has_title and chart.chart_title.has_text_frame:
            lines.append(chart.chart_title.text_frame.text.strip())
        for plot in chart.plots:
            categories = [str(category) for category in plot.categories]
            for series in plot.series:
                values = [str(value) for value in series.values]
                pairs = [f"{c}: {v}" for c, v in zip(categories, values)] if categories else values
                lines.append(f"{series.name}: " + ", ".join(pairs))
        return lines


class EPUBProcessor(PartedProcessor):
    """EPUB books: the text of each file in the book, usually a chapter, in reading order"""

    format = FileFormat.EPUB
    suffixes = (".epub",)
    mime_type = "application/epub+zip"
    MAX_CHAPTER_BYTES = 50 * 1024 * 1024

    def read_parts(self, file_path: str) -> Tuple[List[str], Dict[str, Any]]:
        import posixpath
        import re
        import zipfile
        from urllib.parse import unquote

        from bs4 import BeautifulSoup, NavigableString
        from defusedxml import ElementTree

        with zipfile.ZipFile(file_path) as book:
            names = set(book.namelist())

            def read(name: str) -> bytes:
                if book.getinfo(name).file_size > self.MAX_CHAPTER_BYTES:
                    raise FileProcessingError(f"{name} in the book is too large to read")
                return book.read(name)

            locked = set()
            if "META-INF/encryption.xml" in names:
                for item in ElementTree.fromstring(read("META-INF/encryption.xml")).iterfind(".//{*}CipherReference"):
                    locked.add(unquote(item.get("URI", "")))

            rootfile = ElementTree.fromstring(read("META-INF/container.xml")).find(".//{*}rootfile")
            package_path = unquote(rootfile.get("full-path"))
            package = ElementTree.fromstring(read(package_path))
            base = posixpath.dirname(package_path)
            manifest = {
                item.get("id"): posixpath.normpath(posixpath.join(base, unquote(item.get("href", ""))))
                for item in package.iterfind(".//{*}manifest/{*}item")
            }
            order = [manifest.get(ref.get("idref")) for ref in package.iterfind(".//{*}spine/{*}itemref")]
            chapters = [name for name in order if name in names]
            if locked.intersection(chapters):
                raise FileProcessingError("the book is copy-protected (DRM); its text cannot be read")

            texts = []
            for name in chapters:
                soup = BeautifulSoup(read(name), "html.parser")
                for tag in soup(["script", "style", "title"]):
                    tag.decompose()
                # Line breaks in the source are only spaces to a reader, except in <pre>.
                for text in soup.find_all(string=True):
                    if type(text) is NavigableString and not text.find_parent("pre"):
                        text.replace_with(re.sub(r"\s+", " ", text))
                for tag in soup.find_all("br"):
                    tag.replace_with("\n")
                for tag in soup.find_all(["td", "th"]):
                    tag.append(" ")
                # A blank line between blocks: chunking splits on paragraphs.
                for tag in soup.find_all(self.BLOCKS):
                    tag.append("\n\n")
                lines = "\n".join(" ".join(line.split()) for line in soup.get_text().splitlines())
                texts.append(re.sub(r"\n{3,}", "\n\n", lines))

            def field(name: str) -> Optional[str]:
                return (package.findtext(f".//{{http://purl.org/dc/elements/1.1/}}{name}") or "").strip() or None

            return texts, {"title": field("title"), "author": field("creator")}

    # Tags that end a paragraph; text inside others (em, span, a) stays in its sentence.
    BLOCKS = ["p", "div", "li", "tr", "blockquote", "pre", "h1", "h2", "h3", "h4", "h5", "h6",
              "dt", "dd", "figcaption", "section"]


class MailboxProcessor(PartedProcessor):
    """Mailbox files (.mbox): one part per message"""

    format = FileFormat.MBOX
    suffixes = (".mbox",)
    mime_type = "application/mbox"

    def read_parts(self, file_path: str) -> Tuple[List[str], Dict[str, Any]]:
        import mailbox
        from email.parser import BytesParser
        from email.policy import default

        messages = []
        box = mailbox.mbox(file_path, factory=BytesParser(policy=default).parse, create=False)
        try:
            for number, message in enumerate(box, 1):
                try:
                    messages.append(self._message_text(message))
                except Exception as e:
                    logger.warning(f"Skipped message {number} of {os.path.basename(file_path)}: {e}")
        finally:
            box.close()
        if not messages:
            raise FileProcessingError("no mail message could be read from the file")
        return messages, {}

    @staticmethod
    def _message_text(message) -> str:
        body = message.get_body(preferencelist=("plain", "html"))
        text = body.get_content() if body is not None else ""
        if body is not None and body.get_content_subtype() == "html":
            from bs4 import BeautifulSoup

            text = BeautifulSoup(text, "html.parser").get_text("\n")
        heads = [f"{name}: {message[name]}" for name in ("Date", "From", "To", "Subject") if message[name]]
        return "\n".join(heads) + "\n\n" + text.strip()


class NotebookProcessor(PartedProcessor):
    """Jupyter notebooks: the source of each cell, without its outputs"""

    format = FileFormat.IPYNB
    suffixes = (".ipynb",)
    mime_type = "application/x-ipynb+json"

    def read_parts(self, file_path: str) -> Tuple[List[str], Dict[str, Any]]:
        import json

        with open(file_path, encoding="utf-8-sig") as f:
            notebook = json.load(f)
        # Notebooks before format 4 keep their cells in worksheets, and call the source "input".
        cells = notebook.get("cells") or [
            cell for sheet in notebook.get("worksheets", []) for cell in sheet.get("cells", [])]
        sources = [cell.get("source", cell.get("input", "")) for cell in cells]
        return ["".join(source) for source in sources], {}


class HWPProcessor(PartedProcessor):
    """Hangul Word Processor 5 files (.hwp): one part per section"""

    format = FileFormat.HWP
    suffixes = (".hwp",)
    mime_type = "application/x-hwp"
    PARAGRAPH_TEXT = 67  # HWPTAG_PARA_TEXT
    MAX_SECTION_BYTES = 100 * 1024 * 1024

    def read_parts(self, file_path: str) -> Tuple[List[str], Dict[str, Any]]:
        import olefile

        with olefile.OleFileIO(file_path) as document:
            flags = int.from_bytes(document.openstream("FileHeader").read()[36:40], "little")
            if flags & 2:
                raise FileProcessingError("the document is password-protected; its text cannot be read without the password")
            numbers = sorted(
                int(entry[1][len("Section"):]) for entry in document.listdir()
                if entry[0] == "BodyText" and entry[1].startswith("Section"))
            sections = [document.openstream(f"BodyText/Section{number}").read() for number in numbers]
        return [self._section_text(self._inflate(data) if flags & 1 else data) for data in sections], {}

    def _inflate(self, data: bytes) -> bytes:
        import zlib

        inflater = zlib.decompressobj(-15)
        section = inflater.decompress(data, self.MAX_SECTION_BYTES)
        if inflater.unconsumed_tail:
            raise FileProcessingError("a section of the document is too large to read")
        return section

    def _section_text(self, data: bytes) -> str:
        paragraphs, position = [], 0
        while position + 4 <= len(data):
            header = int.from_bytes(data[position:position + 4], "little")
            position += 4
            size = header >> 20
            if size == 0xFFF:  # the real size follows when it does not fit in 12 bits
                size = int.from_bytes(data[position:position + 4], "little")
                position += 4
            if header & 0x3FF == self.PARAGRAPH_TEXT:
                paragraphs.append(self._paragraph(data[position:position + size]))
            position += size
        return "\n".join(text for text in paragraphs if text.strip())

    @staticmethod
    def _paragraph(data: bytes) -> str:
        """The text of one paragraph. Codes below 32 are controls: tables, pictures
        and fields take eight units, line breaks and special spaces take one."""
        kept, position = bytearray(), 0
        while position + 2 <= len(data):
            code = int.from_bytes(data[position:position + 2], "little")
            if code >= 32:
                kept += data[position:position + 2]
                position += 2
            elif code in (0, 10, 13) or code >= 24:
                kept += "\n".encode("utf-16-le") if code == 10 else (b" \x00" if code >= 24 else b"")
                position += 2
            else:
                kept += b"\t\x00" if code == 9 else b""
                position += 16
        return kept.decode("utf-16-le", errors="replace")


class EnhancedFileProcessor:
    """Main file processor with support for multiple formats"""
    
    def __init__(self):
        self.processors = {
            FileFormat.CSV: CSVProcessor(),
            FileFormat.PDF: PDFProcessor(),
            FileFormat.DOCX: DOCXProcessor(),
            FileFormat.XML: XMLProcessor(),
            # Phase 2A: Added image processors
            FileFormat.JPG: ImageProcessor(),
            FileFormat.JPEG: ImageProcessor(),
            FileFormat.PNG: ImageProcessor(),
            FileFormat.GIF: ImageProcessor(),
            FileFormat.BMP: ImageProcessor(),
            FileFormat.WEBP: ImageProcessor(),
            FileFormat.SVG: SVGProcessor(),
            # Phase 2A.2: Added Excel processors
            FileFormat.XLSX: ExcelProcessor(),
            FileFormat.XLS: ExcelProcessor(),
            FileFormat.XLSM: ExcelProcessor(),
            FileFormat.XLSB: ExcelProcessor(),
            FileFormat.PPTX: PPTXProcessor(),
            FileFormat.EPUB: EPUBProcessor(),
            FileFormat.MBOX: MailboxProcessor(),
            FileFormat.IPYNB: NotebookProcessor(),
            FileFormat.HWP: HWPProcessor(),
        }
        
        # Register additional simple processors
        self._register_simple_processors()
    
    def _register_simple_processors(self):
        """Register simple text-based processors"""
        # These will be implemented as needed
        pass
    
    def detect_format(self, file_path: str) -> Optional[FileFormat]:
        """Detect file format based on extension and content"""
        file_path_lower = file_path.lower()
        
        if file_path_lower.endswith('.csv'):
            return FileFormat.CSV
        elif file_path_lower.endswith('.pdf'):
            return FileFormat.PDF
        elif file_path_lower.endswith(('.docx', '.doc')):
            return FileFormat.DOCX
        elif file_path_lower.endswith('.xml'):
            return FileFormat.XML
        elif file_path_lower.endswith(('.html', '.htm')):
            return FileFormat.HTML
        elif file_path_lower.endswith('.json'):
            return FileFormat.JSON
        elif file_path_lower.endswith(('.yaml', '.yml')):
            return FileFormat.YAML
        elif file_path_lower.endswith('.md'):
            return FileFormat.MD
        elif file_path_lower.endswith('.txt'):
            return FileFormat.TXT
        # Phase 2A: Added image format detection
        elif file_path_lower.endswith(('.jpg', '.jpeg')):
            return FileFormat.JPEG
        elif file_path_lower.endswith('.png'):
            return FileFormat.PNG
        elif file_path_lower.endswith('.gif'):
            return FileFormat.GIF
        elif file_path_lower.endswith('.bmp'):
            return FileFormat.BMP
        elif file_path_lower.endswith('.webp'):
            return FileFormat.WEBP
        elif file_path_lower.endswith('.svg'):
            return FileFormat.SVG
        # Phase 2A.2: Added Excel format detection
        elif file_path_lower.endswith('.xlsx'):
            return FileFormat.XLSX
        elif file_path_lower.endswith('.xls'):
            return FileFormat.XLS
        elif file_path_lower.endswith('.xlsm'):
            return FileFormat.XLSM
        elif file_path_lower.endswith('.xlsb'):
            return FileFormat.XLSB

        for format_type, processor in self.processors.items():
            if isinstance(processor, PartedProcessor) and processor.can_process(file_path):
                return format_type

        return None
    
    def can_process(self, file_path: str) -> bool:
        """Check if file can be processed"""
        format_type = self.detect_format(file_path)
        return format_type is not None and format_type in self.processors
    
    def process_file(self, file_path: str, raise_errors: bool = False) -> Optional[ProcessedContent]:
        """Process a file and return structured content.

        Returns None when no processor handles the file's type. A file of a
        supported type that cannot be read also gives None, which the indexing
        pipeline takes as "use the legacy reader"; with ``raise_errors`` it
        raises :class:`FileProcessingError` carrying the reason instead.
        """
        format_type = self.detect_format(file_path)
        if not format_type or format_type not in self.processors:
            logger.warning(f"No processor available for file: {file_path}")
            return None

        try:
            return self.processors[format_type].process(file_path)
        except Exception as e:
            logger.error(f"Error processing file {file_path}: {e}")
            if raise_errors:
                raise FileProcessingError(failure_reason(file_path, e)) from e
            return None
    
    def generate_file(self, content: str, output_path: str, format_type: FileFormat, **kwargs) -> bool:
        """Generate a file in the specified format"""
        try:
            if format_type not in self.processors:
                logger.error(f"No generator available for format: {format_type}")
                return False
            
            processor = self.processors[format_type]
            return processor.generate(content, output_path, **kwargs)
            
        except Exception as e:
            logger.error(f"Error generating file {output_path}: {e}")
            return False
    
    def batch_process(self, file_paths: List[str]) -> List[ProcessedContent]:
        """Process multiple files in batch"""
        results = []
        
        for file_path in file_paths:
            try:
                result = self.process_file(file_path)
                if result:
                    results.append(result)
                else:
                    logger.warning(f"Failed to process: {file_path}")
            except Exception as e:
                logger.error(f"Error in batch processing {file_path}: {e}")
                continue
        
        return results
    
    def get_supported_formats(self) -> List[FileFormat]:
        """Get list of supported file formats"""
        return list(self.processors.keys())
    
    def get_format_info(self, format_type: FileFormat) -> Dict[str, Any]:
        """Get information about a specific format"""
        format_info = {
            FileFormat.CSV: {
                "name": "Comma Separated Values",
                "extensions": [".csv"],
                "mime_types": ["text/csv"],
                "can_generate": True,
                "can_process": True,
                "features": ["tables", "structured_data", "headers"]
            },
            FileFormat.PDF: {
                "name": "Portable Document Format",
                "extensions": [".pdf"],
                "mime_types": ["application/pdf"],
                "can_generate": False,  # Requires additional libraries
                "can_process": True,
                "features": ["text_extraction", "metadata", "page_count"]
            },
            FileFormat.DOCX: {
                "name": "Microsoft Word Document",
                "extensions": [".docx", ".doc"],
                "mime_types": ["application/vnd.openxmlformats-officedocument.wordprocessingml.document"],
                "can_generate": True,
                "can_process": True,
                "features": ["tables", "formatting", "metadata", "text_extraction"]
            },
            FileFormat.XML: {
                "name": "Extensible Markup Language",
                "extensions": [".xml"],
                "mime_types": ["application/xml", "text/xml"],
                "can_generate": True,
                "can_process": True,
                "features": ["structured_data", "attributes", "hierarchical"]
            },
            # Phase 2A: Added image format info
            FileFormat.JPEG: {
                "name": "JPEG Image",
                "extensions": [".jpg", ".jpeg"],
                "mime_types": ["image/jpeg"],
                "can_generate": False,
                "can_process": True,
                "features": ["ocr", "text_extraction", "vision_model"]
            },
            FileFormat.PNG: {
                "name": "PNG Image",
                "extensions": [".png"],
                "mime_types": ["image/png"],
                "can_generate": False,
                "can_process": True,
                "features": ["ocr", "text_extraction", "vision_model"]
            },
            FileFormat.GIF: {
                "name": "GIF Image",
                "extensions": [".gif"],
                "mime_types": ["image/gif"],
                "can_generate": False,
                "can_process": True,
                "features": ["ocr", "text_extraction", "vision_model"]
            },
            FileFormat.BMP: {
                "name": "Bitmap Image",
                "extensions": [".bmp"],
                "mime_types": ["image/bmp"],
                "can_generate": False,
                "can_process": True,
                "features": ["ocr", "text_extraction", "vision_model"]
            },
            FileFormat.WEBP: {
                "name": "WebP Image",
                "extensions": [".webp"],
                "mime_types": ["image/webp"],
                "can_generate": False,
                "can_process": True,
                "features": ["ocr", "text_extraction", "vision_model"]
            },
            FileFormat.SVG: {
                "name": "SVG Vector Image",
                "extensions": [".svg"],
                "mime_types": ["image/svg+xml"],
                "can_generate": False,
                "can_process": True,
                "features": ["text_extraction"]
            },
            # Phase 2A.2: Added Excel format info
            FileFormat.XLSX: {
                "name": "Microsoft Excel Document (XLSX)",
                "extensions": [".xlsx"],
                "mime_types": ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"],
                "can_generate": False,
                "can_process": True,
                "features": ["structured_data", "tables", "text_extraction"]
            },
            FileFormat.XLS: {
                "name": "Microsoft Excel Document (XLS)",
                "extensions": [".xls"],
                "mime_types": ["application/vnd.ms-excel"],
                "can_generate": False,
                "can_process": True,
                "features": ["structured_data", "tables", "text_extraction"]
            },
            FileFormat.XLSM: {
                "name": "Microsoft Excel Document (XLSM)",
                "extensions": [".xlsm"],
                "mime_types": ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"],
                "can_generate": False,
                "can_process": True,
                "features": ["structured_data", "tables", "text_extraction"]
            },
            FileFormat.XLSB: {
                "name": "Microsoft Excel Document (XLSB)",
                "extensions": [".xlsb"],
                "mime_types": ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"],
                "can_generate": False,
                "can_process": True,
                "features": ["structured_data", "tables", "text_extraction"]
            }
        }
        
        processor = self.processors.get(format_type)
        if isinstance(processor, PartedProcessor):
            return {
                "name": processor.__doc__.split(":")[0].split(" (")[0],
                "extensions": list(processor.suffixes),
                "mime_types": [processor.mime_type],
                "can_generate": False,
                "can_process": True,
                "features": ["text_extraction"],
            }

        return format_info.get(format_type, {})

# Convenience functions for easy integration
def create_file_processor() -> EnhancedFileProcessor:
    """Create a new enhanced file processor instance"""
    return EnhancedFileProcessor()

def process_single_file(file_path: str) -> Optional[ProcessedContent]:
    """Process a single file using the enhanced file processor"""
    processor = create_file_processor()
    return processor.process_file(file_path)

def get_supported_file_formats() -> List[FileFormat]:
    """Get list of all supported file formats"""
    processor = create_file_processor()
    return processor.get_supported_formats()

# Phase 2A: Image-specific convenience functions
def is_image_file_supported(file_path: str) -> bool:
    """Check if an image file is supported for processing"""
    # Basic format check without requiring service imports
    image_extensions = {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp', '.svg'}
    return Path(file_path).suffix.lower() in image_extensions

def get_image_service_status() -> Dict[str, Any]:
    """Get status of image processing capabilities"""
    try:
        from backend.services.image_content_service import get_image_service_status
        return get_image_service_status()
    except ImportError:
        return {
            'service_available': False,
            'vision_model_available': False,
            'error': 'Image content service not installed',
            'supported_formats': ['.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp', '.svg'],
            'max_image_size_mb': 10,
            'import_source': 'none',
            'fallback_mode': True
        }

# Phase 2A.2: Excel-specific convenience functions
def is_excel_file_supported(file_path: str) -> bool:
    """Check if an Excel file is supported for processing"""
    # Basic format check without requiring service imports
    excel_extensions = {'.xlsx', '.xls', '.xlsm', '.xlsb'}
    return Path(file_path).suffix.lower() in excel_extensions

def get_excel_service_status() -> Dict[str, Any]:
    """Get status of Excel processing capabilities"""
    try:
        from backend.services.excel_content_service import get_excel_service_status
        return get_excel_service_status()
    except ImportError:
        return {
            'service_available': False,
            'pandas_available': False,
            'openpyxl_available': False,
            'error': 'Excel content service not installed',
            'supported_formats': ['.xlsx', '.xls', '.xlsm', '.xlsb'],
            'max_file_size_mb': 100,
            'fallback_mode': True
        } 