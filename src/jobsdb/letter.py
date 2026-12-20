"""共享 B 版的固定正文，导出方式由调用方选择。"""
from pathlib import Path

from docx import Document
from docx.document import Document as DocxDocument

from src.utils.coverLetter import CoverLetterPDF
from src.utils.strings import DOCUMENT_STYLE


def base_letter(op: CoverLetterPDF) -> DocxDocument:
    """复用 B 版称呼、项目经历及结尾。固定用语避免隐含行业和虚构年限。"""
    resume, ref = DOCUMENT_STYLE["B"]
    op.resume_path = str((Path(op.input_docx_folder) / (resume + ".pdf")).resolve())
    doc = Document(op._resolve_cover_letter_template_path(ref))
    paragraphs = doc.paragraphs
    if len(paragraphs) != 9 or "JoJo Ventures" not in paragraphs[5].text or "AI-Care" not in paragraphs[4].text:
        raise ValueError("B 套模板已变化，需复核")
    paragraphs[2].text = (
        "I am applying for the [[job_title]] position at [[company]]. I earned my MSc in Artificial Intelligence "
        "and Big Data Computing at The Hong Kong Polytechnic University. My experience spans applied machine "
        "learning research and building software that connects language models to real users.")
    paragraphs[3].text = (
        "At PolyU, I worked on language model fine-tuning and quantization for large-scale text analysis. "
        "I also implemented graph neural network baselines and evaluated them on time-series data.")
    paragraphs[4].text = "For AI-Care," + paragraphs[4].text.split("For AI-Care,", 1)[1]
    paragraphs[6].text = (
        "I would welcome the opportunity to bring this experience in Python, model integration and "
        "backend development to your engineering team.")
    paragraphs[7].text = ""
    paragraphs[8].text = "Thank you for considering my application. I would be glad to discuss these projects in an interview."
    return doc
