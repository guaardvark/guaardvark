#!/usr/bin/env python3
"""
Agent Output Parser
Parses LLM responses to extract tool calls using structured output
"""

import logging
import re
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class ToolCall(BaseModel):
    """Single tool call (Pydantic model following existing patterns)"""
    tool_name: str = Field(description="Name of the tool to call")
    parameters: Dict[str, Any] = Field(description="Parameters for the tool", default_factory=dict)
    reasoning: Optional[str] = Field(description="Why calling this tool", default=None)


class ToolCallResponse(BaseModel):
    """LLM response with tool calls (like GenerationResult pattern)"""
    thoughts: Optional[str] = Field(description="LLM's reasoning about the task", default=None)
    tool_calls: List[ToolCall] = Field(description="List of tool calls to execute", default_factory=list)
    final_answer: Optional[str] = Field(description="Final answer if no tools needed", default=None)


def parse_tool_calls_structured(llm_response: str, llm=None) -> ToolCallResponse:
    """
    Parse tool calls from LLM response using JSON-first approach.
    Falls back to XML parsing, then LLM parsing as last resort.

    Args:
        llm_response: Raw LLM response text
        llm: LLM instance (only used as fallback)

    Returns:
        ToolCallResponse with parsed tool calls
    """
    # PRIMARY: Try JSON parsing first (expected with structured output)
    json_result = parse_tool_calls_json(llm_response)

    # If JSON parsing produced a structurally valid result (has thoughts or
    # tool_calls or final_answer), trust it — even if tool_calls is empty.
    # This prevents XML fallback from misinterpreting raw JSON text.
    json_was_valid = (json_result.thoughts is not None or
                      json_result.tool_calls or
                      json_result.final_answer is not None)

    if json_was_valid:
        if json_result.tool_calls:
            logger.info(f"JSON parsing found {len(json_result.tool_calls)} tool calls")
        elif json_result.final_answer:
            logger.info("JSON parsing found final answer")
        else:
            logger.info("JSON parsing found valid structure (no tool calls or answer yet)")
        return json_result

    # FALLBACK: Try XML parsing (backward compat, non-JSON models)
    logger.info("JSON parsing found nothing, trying XML fallback")
    xml_result = parse_tool_calls_xml(llm_response)

    if xml_result.tool_calls:
        logger.info(f"XML fallback found {len(xml_result.tool_calls)} tool calls")
        return xml_result

    if xml_result.final_answer:
        logger.info("XML fallback found final answer")
        return xml_result

    # LAST RESORT: Only use LLM parsing if both JSON and XML found nothing
    logger.warning("JSON and XML parsing found nothing, trying LLM parsing as fallback")
    try:
        from backend.utils.llm_service import generate_structured_output
        
        # Extraction prompt for the LLM
        extraction_prompt = f"""Analyze this response and extract any tool calls:

{llm_response}

If the response contains tool calls (marked with <tool_call> tags or mentions of using tools), extract them.
If it's a final answer with no tool calls, set final_answer with the response text.

Tool calls should have:
- tool_name: the name of the tool
- parameters: a dictionary of parameter names and values
- reasoning: why the tool is being called

Output the structured data.
"""
        
        # Use existing structured output system
        result = generate_structured_output(
            prompt=extraction_prompt,
            output_cls=ToolCallResponse,
            llm=llm
        )
        
        logger.info(f"LLM parsing found: {len(result.tool_calls)} tool calls, has final answer: {result.final_answer is not None}")
        return result
        
    except Exception as e:
        logger.error(f"LLM parsing also failed: {e}", exc_info=True)
        # Return XML result as final fallback (may have empty final_answer)
        return xml_result


def parse_tool_calls_xml(llm_response: str) -> ToolCallResponse:
    """
    Fallback XML parser for tool calls
    Parses <tool_call> tags directly
    
    Args:
        llm_response: Raw LLM response
        
    Returns:
        ToolCallResponse
    """
    try:
        tool_calls = []

        # Find all <tool_call> blocks
        tool_call_pattern = r'<tool_call>(.*?)</tool_call>'
        matches = re.findall(tool_call_pattern, llm_response, re.DOTALL)

        # Fallback: if no <tool_call> wrappers, look for bare <tool>name</tool> blocks
        # Many models output <tool>name</tool><param>val</param> without the wrapper
        if not matches:
            bare_tool_pattern = r'<tool>([\w_]+)</tool>'
            bare_matches = list(re.finditer(bare_tool_pattern, llm_response))
            if bare_matches:
                for i, m in enumerate(bare_matches):
                    start = m.start()
                    # Grab text from this <tool> tag to the next one (or end)
                    end = bare_matches[i + 1].start() if i + 1 < len(bare_matches) else len(llm_response)
                    block = llm_response[start:end]
                    matches.append(block)
                logger.info(f"No <tool_call> wrappers found, extracted {len(matches)} bare <tool> blocks")

        for match in matches:
            # Extract tool name
            tool_name_match = re.search(r'<tool>(.*?)</tool>', match)
            if not tool_name_match:
                continue
            tool_name = tool_name_match.group(1).strip()

            # Extract parameters (DOTALL to handle multi-line values)
            params = {}
            param_pattern = r'<(\w+)>(.*?)</\1>'
            param_matches = re.findall(param_pattern, match, re.DOTALL)
            logger.debug(f"XML param_matches for {tool_name}: {[(n, v[:80]) for n, v in param_matches]}")

            # Handle two possible formats:
            # Format 1: Direct parameter names: <query>value</query>
            # Format 2: Nested format: <parameter>query</parameter><value>value</value>
            #   Also handles <parameter_name>query</parameter_name><value>value</value>
            has_nested_format = any(name in ('parameter', 'parameter_name') for name, _ in param_matches)

            if has_nested_format:
                # Handle nested parameter/value format
                # Collect all parameter_name and value entries in order
                param_names_queue = []
                value_queue = []
                other_params = {}

                # The FIRST <tool> tag is always the structural tool-name (matched
                # earlier into tool_name). Any *subsequent* <tool> is a real
                # parameter — this matters when a tool's own schema includes a
                # parameter literally named "tool" (e.g. mcp_execute).
                seen_structural_tool = False
                for pm_name, pm_val in param_matches:
                    if pm_name == 'tool' and not seen_structural_tool:
                        seen_structural_tool = True
                        continue
                    if pm_name in ('parameter', 'parameter_name'):
                        param_names_queue.append(pm_val.strip())
                    elif pm_name == 'value':
                        value_queue.append(pm_val.strip())
                    elif pm_name != 'reasoning':
                        # Direct-format tag mixed into nested format. Includes
                        # the second-or-later <tool> element when the tool's
                        # schema has a parameter literally called "tool".
                        other_params[pm_name] = pm_val.strip()

                # Pair parameter names with values positionally
                for i, pname in enumerate(param_names_queue):
                    if i < len(value_queue):
                        params[pname] = value_queue[i]
                    else:
                        logger.warning(f"Parameter '{pname}' has no matching value")

                # Handle orphan values (more values than parameter names)
                # These can't be assigned without schema info, log them
                if len(value_queue) > len(param_names_queue):
                    orphan_count = len(value_queue) - len(param_names_queue)
                    logger.warning(f"{orphan_count} orphan value(s) without parameter names")

                # Include any direct-format params found in the block
                params.update(other_params)

                # Handle unclosed last <value> tag: if we have more param names
                # than values, try to extract text after the last matched tag
                if len(param_names_queue) > len(value_queue):
                    missing_param = param_names_queue[len(value_queue)]
                    # Find text after the last matched tag up to end of block
                    last_tag_end = 0
                    for pm_name, pm_val in param_matches:
                        tag_pattern = f'<{pm_name}>{re.escape(pm_val)}</{pm_name}>'
                        tag_match = re.search(tag_pattern, match[last_tag_end:], re.DOTALL)
                        if tag_match:
                            last_tag_end += tag_match.end()
                    # Look for unclosed <value>content or bare text after last tag
                    remaining = match[last_tag_end:].strip()
                    unclosed_value = re.search(r'<value>(.*?)(?:</value>|$)', remaining, re.DOTALL)
                    if unclosed_value and unclosed_value.group(1).strip():
                        params[missing_param] = unclosed_value.group(1).strip()
                        logger.info(f"Recovered unclosed value for param '{missing_param}'")
            else:
                # Direct format: parameter name is the tag name. The FIRST
                # <tool> tag is the structural tool-name (already captured by
                # tool_name_match above). Any *subsequent* <tool> is a real
                # parameter — needed for tools whose schema includes a
                # parameter literally named "tool" (e.g. mcp_execute).
                seen_structural_tool = False
                for param_name, param_value in param_matches:
                    if param_name == 'tool' and not seen_structural_tool:
                        seen_structural_tool = True
                        continue
                    if param_name in ('reasoning', 'tool_call'):
                        continue
                    params[param_name] = param_value.strip()

            # Strip wrapping quotes from values (LLMs often quote XML values)
            for k in list(params.keys()):
                v = params[k]
                if isinstance(v, str) and len(v) >= 2:
                    if (v.startswith("'") and v.endswith("'")) or \
                       (v.startswith('"') and v.endswith('"')):
                        params[k] = v[1:-1]

            logger.debug(f"XML parsed params for {tool_name}: {list(params.keys())} = {params}")

            # Extract reasoning
            reasoning_match = re.search(r'<reasoning>(.*?)</reasoning>', match, re.DOTALL)
            reasoning = reasoning_match.group(1).strip() if reasoning_match else None

            tool_calls.append(ToolCall(
                tool_name=tool_name,
                parameters=params,
                reasoning=reasoning
            ))

        # Fallback: try function-call syntax like  tool_name(param=value, ...)
        # Some models (llama3) output this instead of XML.
        if not tool_calls:
            func_call_pattern = r'(\w+)\s*\(\s*([\w_]+=.+?)\s*\)'
            func_matches = re.finditer(func_call_pattern, llm_response, re.DOTALL)
            for fm in func_matches:
                func_name = fm.group(1).strip()
                args_str = fm.group(2).strip()
                # Only match known tool-like names (has underscore or is a registered name)
                if '_' not in func_name and func_name not in ('search', 'generate', 'analyze'):
                    continue
                params = {}
                # Parse key=value pairs (handling commas inside quoted strings)
                for kv_match in re.finditer(r'(\w+)\s*=\s*(?:"((?:[^"\\]|\\.)*)"|\'((?:[^\'\\]|\\.)*)\'|([^,\)]+))', args_str):
                    key = kv_match.group(1)
                    val = kv_match.group(2) or kv_match.group(3) or kv_match.group(4)
                    if val:
                        params[key] = val.strip()
                if params:
                    tool_calls.append(ToolCall(
                        tool_name=func_name,
                        parameters=params,
                        reasoning=None,
                    ))
                    logger.info(f"Func-call fallback parsed: {func_name}({list(params.keys())})")

        # If no tool calls found, check if this looks like a final answer
        if not tool_calls:
            # Check if response contains explicit answer indicators
            answer_indicators = [
                'final answer', 'answer:', 'conclusion:', 'summary:',
                'based on', 'according to', 'the answer is'
            ]
            
            response_lower = llm_response.lower()
            has_answer_indicator = any(indicator in response_lower for indicator in answer_indicators)
            
            # Only treat as final answer if it looks like one (not just empty/error)
            if has_answer_indicator or len(llm_response.strip()) > 50:
                # Remove any partial XML tags
                clean_response = re.sub(r'<[^>]*>', '', llm_response)
                cleaned = clean_response.strip()
                if cleaned:
                    return ToolCallResponse(
                        final_answer=cleaned
                    )
            
            # If no clear answer, return empty (will trigger another iteration)
            return ToolCallResponse(
                thoughts=llm_response.strip() if llm_response.strip() else None,
                tool_calls=[],
                final_answer=None
            )
        
        # Extract thoughts (text before first tool call)
        first_tool_call_pos = llm_response.find('<tool_call>')
        thoughts = llm_response[:first_tool_call_pos].strip() if first_tool_call_pos > 0 else None
        
        return ToolCallResponse(
            thoughts=thoughts,
            tool_calls=tool_calls
        )
        
    except Exception as e:
        logger.error(f"XML parsing failed: {e}", exc_info=True)
        # Return response as final answer
        return ToolCallResponse(
            final_answer=llm_response
        )


def _coerce_parameters_object(params: Any) -> Dict[str, Any]:
    """Models sometimes emit parameters as a JSON *string*; decode it."""
    import json

    if isinstance(params, dict):
        return params
    if isinstance(params, str):
        try:
            decoded = json.loads(params)
            if isinstance(decoded, dict):
                return decoded
        except json.JSONDecodeError:
            pass
        return {"input": params} if params.strip() else {}
    return {}


def parse_tool_calls_json(llm_response: str) -> ToolCallResponse:
    """
    Parse JSON-formatted tool calls from LLM response.
    Returns empty ToolCallResponse on failure (signals to try next parser).

    Args:
        llm_response: Raw LLM response

    Returns:
        ToolCallResponse (empty if not valid JSON)
    """
    try:
        import json

        text = llm_response.strip()

        # Strip markdown code fences if present
        if text.startswith('```json'):
            text = text[7:]
        elif text.startswith('```'):
            text = text[3:]
        if text.endswith('```'):
            text = text[:-3]
        text = text.strip()

        # Try direct parse first (structured output produces clean JSON)
        data = None
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            # Fallback: find JSON object in response text
            match = re.search(r'\{.*\}', text, re.DOTALL)
            if not match:
                return ToolCallResponse()  # Empty = try next parser
            data = json.loads(match.group(0))

        # Parse tool calls — normalize field names for robustness
        tool_calls = []
        for tc in data.get('tool_calls', []):
            if isinstance(tc, dict):
                # OpenAI style nests {"function": {"name", "arguments"}}
                fn = tc.get('function') if isinstance(tc.get('function'), dict) else {}
                params = next(
                    (v for v in (tc.get('parameters'), tc.get('arguments'), tc.get('args'),
                                 tc.get('input'), fn.get('arguments')) if v is not None),
                    {},
                )
                tool_calls.append(ToolCall(
                    tool_name=tc.get('tool_name', tc.get('tool', tc.get('name', fn.get('name', '')))),
                    parameters=_coerce_parameters_object(params),
                    reasoning=tc.get('reasoning')
                ))

        return ToolCallResponse(
            thoughts=data.get('thoughts'),
            tool_calls=tool_calls,
            final_answer=data.get('final_answer')
        )

    except Exception as e:
        logger.debug(f"JSON parsing failed (expected for non-JSON): {e}")
        return ToolCallResponse()  # Empty = try next parser



def relativize_local_paths(text: str) -> str:
    """Absolute paths under the install become install-relative before the
    model sees them, so an answer says outputs/csv/report.csv rather than the
    machine's home directory (the same path then reaches the user verbatim)."""
    if not text or "/" not in text:
        return text
    try:
        from backend.config import STORAGE_DIR
        from pathlib import Path
        storage = str(STORAGE_DIR).rstrip("/")
        repo = str(Path(storage).parent).rstrip("/")
        if storage:
            text = text.replace(storage + "/", "data/")
        if repo and len(repo) > 1:
            text = text.replace(repo + "/", "")
    except Exception:
        pass
    return text


_MAX_METADATA_VALUE_CHARS = 300
_MAX_METADATA_CHARS = 2000
_MAX_OUTPUT_CHARS = 12000
_BULKY_METADATA_KEYS = {"screenshot", "image", "image_base64", "base64", "data", "html", "content",
                        "raw", "result"}
# Kept with the saved reply for the pages that read it; says nothing the output does not.
_RECORD_ONLY_KEYS = {"passages_from"}


def _compact_metadata(metadata: Any) -> Any:
    """Metadata is for the UI and logs; keep only small values for the LLM.

    Browser tools put full screenshots (base64) and page HTML in metadata,
    which used to be serialised straight into the prompt.
    """
    import json

    if not isinstance(metadata, dict):
        return metadata
    compact = {}
    for key, value in metadata.items():
        if key in _RECORD_ONLY_KEYS:
            continue
        if key in _BULKY_METADATA_KEYS and isinstance(value, (str, bytes, dict, list)):
            compact[key] = f"[{key} omitted]"
        elif isinstance(value, str) and len(value) > _MAX_METADATA_VALUE_CHARS:
            compact[key] = value[:_MAX_METADATA_VALUE_CHARS] + f"...[{len(value)} chars]"
        elif isinstance(value, (dict, list)):
            text = json.dumps(value, default=str)
            compact[key] = value if len(text) <= _MAX_METADATA_VALUE_CHARS else f"[{type(value).__name__}, {len(text)} chars omitted]"
        else:
            compact[key] = value
    if len(json.dumps(compact, default=str)) > _MAX_METADATA_CHARS:
        return {k: v for k, v in list(compact.items())[:10]}
    return compact


def _cap(text: str) -> str:
    if len(text) > _MAX_OUTPUT_CHARS:
        return text[:_MAX_OUTPUT_CHARS] + f"\n...[truncated {len(text) - _MAX_OUTPUT_CHARS} chars]"
    return text


def failure_text(result) -> str:
    """Why a tool failed, in words: its error, else what it returned.

    A failed result with output and no error used to reach the model as
    "Error: None"; the screen agent's "Task failed: timeout" sat unread in
    the output, and the model told the user the tool had been blocked.
    """
    error = str(result.error).strip() if result.error else ""
    if error:
        return error
    output = str(result.output).strip() if result.output is not None else ""
    return output or "the tool failed and gave no reason"


def _outcome_check_line(result) -> str:
    """What outcome_verifier found after the call, for the model to read. Empty
    when nothing was checked or the error already says it."""
    verification = (getattr(result, "metadata", None) or {}).get("verification")
    if not isinstance(verification, dict):
        return ""
    summary = str(verification.get("summary") or "")
    if not summary or summary in str(getattr(result, "error", None) or ""):
        return ""
    return summary


def format_tool_result_for_llm(tool_name: str, result, format: str = 'json') -> str:
    """
    Format tool result for LLM observation.

    Args:
        tool_name: Name of the tool that was executed
        result: ToolResult object
        format: 'json' (default) or 'xml' (legacy)

    Returns:
        Formatted observation text
    """
    if format == 'json':
        import json
        obs = {"tool": tool_name, "status": "success" if result.success else "failed"}
        if result.success:
            output_str = str(result.output) if result.output is not None else ""
            # Sanitize tool output for LLM — strip URLs and paths that the LLM
            # would learn to hallucinate in future turns
            if tool_name in ("generate_image", "generate_animation", "agent_screen_capture"):
                import re
                output_str = re.sub(r'/api/\S+', '[image delivered to user]', output_str)
                output_str = re.sub(r'/home/\S+', '', output_str)
                output_str = re.sub(r'gen_\w+\.png', '', output_str)
            obs["output"] = _cap(relativize_local_paths(output_str))
            # Don't pass metadata with URLs/paths to the LLM
            if result.metadata and tool_name not in ("generate_image", "generate_animation"):
                obs["metadata"] = _compact_metadata(result.metadata)
        else:
            obs["error"] = _cap(failure_text(result))
            # A tool that failed can still have said why at length (the
            # screen agent puts its stop reason and last steps there).
            if result.output and result.error:
                obs["output"] = _cap(relativize_local_paths(str(result.output)))
        if _outcome_check_line(result):
            obs["check"] = _outcome_check_line(result)
        return json.dumps(obs, default=str)

    # Legacy XML format (kept for unified_chat_engine). Metadata comes before
    # the output: the chat cuts a long observation from the end, and the
    # facts about a result (a page's line range, a file's size) must survive.
    prefix, out_text = observation_parts(tool_name, result)
    if not result.success and not out_text:
        return f"{prefix}{_cap(failure_text(result))}\n</observation>"
    return f"{prefix}{_cap(out_text)}\n</observation>"


def observation_parts(tool_name: str, result) -> tuple:
    """The XML observation split in two: everything before the output, and
    the output itself, uncapped. The chat keeps the output in full when it is
    longer than the model's window and shows its head (research_workspace)."""
    check = _outcome_check_line(result)
    if result.success:
        prefix = f"<observation tool='{tool_name}'>\nStatus: Success\n"
        if check:
            prefix += f"{check}\n"
        if result.metadata and tool_name not in ("generate_image", "generate_animation"):
            prefix += f"Metadata: {_compact_metadata(result.metadata)}\n"
        out_text = str(result.output) if result.output else ""
        if tool_name in ("generate_image", "generate_animation", "agent_screen_capture"):
            import re
            out_text = re.sub(r'/api/\S+', '[image delivered to user]', out_text)
            out_text = re.sub(r'/home/\S+', '', out_text)
            out_text = re.sub(r'gen_\w+\.png', '', out_text)
        return prefix + "Output:\n", out_text
    prefix = f"<observation tool='{tool_name}'>\nStatus: Failed\n"
    if check:
        prefix += f"{check}\n"
    if result.output and result.error:
        prefix += f"Error: {_cap(failure_text(result))}\nOutput:\n"
        return prefix, relativize_local_paths(str(result.output))
    return prefix + "Error: ", ""

