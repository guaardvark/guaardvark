# backend/api/excel_api.py
# Phase 2A.2: Excel Content Extraction API
# Provides endpoints for Excel processing status and manual extraction

import logging
from flask import Blueprint, jsonify, request
from pathlib import Path

logger = logging.getLogger(__name__)

excel_bp = Blueprint("excel_api", __name__, url_prefix="/api/excel")


def _extraction_summary(extraction_result: dict) -> dict:
    """What an extraction found, without the cell contents."""
    summary = {
        "success": extraction_result.get('success', False),
        "error": extraction_result.get('error'),
        "text_length": len(extraction_result.get('text_content', '')),
        "worksheets_count": len(extraction_result.get('worksheets', [])),
        "processing_info": extraction_result.get('processing_info', {}),
    }
    metadata = extraction_result.get('metadata')
    if metadata:
        summary["metadata"] = {
            "total_sheets": getattr(metadata, 'total_sheets', 0),
            "total_rows": getattr(metadata, 'total_rows', 0),
            "total_columns": getattr(metadata, 'total_columns', 0),
            "file_format": getattr(metadata, 'file_format', 'unknown'),
            "has_formulas": getattr(metadata, 'has_formulas', False)
        }
    return summary

@excel_bp.route("/status", methods=["GET"])
def excel_service_status():
    """Get status of Excel content extraction service."""
    try:
        from backend.services.excel_content_service import get_excel_service_status
        status = get_excel_service_status()
        
        return jsonify({
            "status": "success",
            "service_status": status
        }), 200
        
    except ImportError:
        return jsonify({
            "status": "error",
            "error": "Excel content service not available",
            "service_status": {
                "service_available": False,
                "pandas_available": False,
                "openpyxl_available": False,
                "error": "Service not installed"
            }
        }), 503
    except Exception as e:
        logger.error(f"Error getting Excel service status: {e}")
        return jsonify({
            "status": "error",
            "error": str(e)
        }), 500

@excel_bp.route("/extract", methods=["POST"])
def extract_content_from_uploaded_excel():
    """Extract structured content from an uploaded Excel file."""
    try:
        # Check if Excel file is provided
        if 'excel' not in request.files:
            return jsonify({
                "status": "error",
                "error": "No Excel file provided"
            }), 400
            
        excel_file = request.files['excel']
        if excel_file.filename == '':
            return jsonify({
                "status": "error", 
                "error": "No Excel file selected"
            }), 400
        
        # Check if it's a supported Excel format
        from backend.services.excel_content_service import is_excel_file
        if not is_excel_file(excel_file.filename):
            return jsonify({
                "status": "error",
                "error": f"Unsupported Excel format: {Path(excel_file.filename).suffix}"
            }), 400
        
        # Save temporarily and extract content
        import tempfile
        import os
        
        suffix = Path(excel_file.filename or "").suffix.lower()
        if suffix in (".xlsx", ".xlsm", ".xls", ".csv"):
            safe_suffix = suffix
        else:
            safe_suffix = ".xlsx"
        with tempfile.NamedTemporaryFile(delete=False, suffix=safe_suffix) as temp_file:
            excel_file.save(temp_file.name)
            temp_path = temp_file.name
            
        try:
            from backend.services.excel_content_service import extract_excel_content
            extraction_result = extract_excel_content(temp_path)
            
            # Clean up temp file
            os.unlink(temp_path)
            
            summary = _extraction_summary(extraction_result)
            if not summary["success"]:
                return jsonify({
                    "status": "error",
                    "error": summary["error"] or "The workbook could not be read",
                    "filename": excel_file.filename,
                    "extraction_summary": summary
                }), 422

            response_data = {
                "status": "success",
                "filename": excel_file.filename,
                "extraction_summary": summary
            }
            
            # Include first 1000 characters of text content as preview
            text_content = extraction_result.get('text_content', '')
            if text_content:
                response_data["text_preview"] = text_content[:1000]
                if len(text_content) > 1000:
                    response_data["text_preview"] += "... (truncated)"
            
            return jsonify(response_data), 200
            
        except Exception as e:
            # Clean up temp file on error
            if os.path.exists(temp_path):
                os.unlink(temp_path)
            raise e
            
    except ImportError:
        return jsonify({
            "status": "error",
            "error": "Excel content service not available"
        }), 503
    except Exception as e:
        logger.error(f"Error extracting content from Excel: {e}")
        return jsonify({
            "status": "error",
            "error": str(e)
        }), 500

@excel_bp.route("/supported-formats", methods=["GET"])
def get_supported_excel_formats():
    """Get list of supported Excel formats."""
    try:
        from backend.services.excel_content_service import excel_extractor
        
        return jsonify({
            "status": "success",
            "supported_formats": list(excel_extractor.supported_formats),
            "max_size_mb": excel_extractor.max_file_size_mb,
            "max_sheets_to_process": excel_extractor.max_sheets_to_process
        }), 200
        
    except ImportError:
        return jsonify({
            "status": "error",
            "error": "Excel content service not available",
            "supported_formats": [],
            "max_size_mb": 0
        }), 503
    except Exception as e:
        logger.error(f"Error getting supported formats: {e}")
        return jsonify({
            "status": "error",
            "error": str(e)
        }), 500

@excel_bp.route("/process-summary/<int:document_id>", methods=["GET"])
def get_excel_processing_summary(document_id):
    """Get processing summary for a specific Excel document: how its indexing
    went, from its row, and what the workbook on disk holds, sheet by sheet."""
    try:
        from backend.models import Document, db
        from backend.services.document_path_resolver import resolve_document_path
        from backend.services.excel_content_service import extract_excel_content, is_excel_file
        from backend.utils.clock import iso_local

        document = db.session.get(Document, document_id)
        if document is None:
            return jsonify({"status": "error", "error": f"Document {document_id} was not found"}), 404
        if not is_excel_file(document.filename):
            return jsonify({
                "status": "error",
                "error": f"{document.filename} is not an Excel workbook"
            }), 400

        response_data = {
            "document_id": document.id,
            "filename": document.filename,
            "indexing": {
                "status": document.index_status,
                "indexed_at": iso_local(document.indexed_at),
                "error": document.error_message
            }
        }
        path = resolve_document_path(document)
        if path is None:
            return jsonify({
                **response_data, "status": "error",
                "error": f"The file of {document.filename} is no longer on disk"
            }), 404

        result = extract_excel_content(str(path))
        summary = _extraction_summary(result)
        if not summary["success"]:
            return jsonify({
                **response_data, "status": "error",
                "error": summary["error"] or "The workbook could not be read",
                "extraction_summary": summary
            }), 422

        summary["worksheets"] = [
            {
                "name": sheet.name, "rows": sheet.row_count, "columns": sheet.column_count,
                "has_data": sheet.has_data, "visible": sheet.visible
            }
            for sheet in result["metadata"].worksheets
        ]
        return jsonify({**response_data, "status": "success", "extraction_summary": summary}), 200

    except Exception as e:
        logger.error(f"Error getting Excel processing summary: {e}")
        return jsonify({
            "status": "error",
            "error": str(e)
        }), 500
