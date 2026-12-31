"""Shared chat system-prompt blocks for Tier 2 (UCE + BrainState).

Single source of truth — do not duplicate rules in brain_state.py and
unified_chat_engine.py separately.
"""

import re

CHAT_TOOL_XML_FORMAT = """TO USE A TOOL, output this exact format:
<tool_call>
<tool>tool_name</tool>
<actual_param_name>value</actual_param_name>
</tool_call>

Use the real parameter names from the TOOLS list above (not the literal word param_name).

Examples:
<tool_call>
<tool>web_search</tool>
<query>current weather in Cleveland</query>
</tool_call>"""

# Shown only when generate_image is on offer: a small model copies an example
# it was shown, and called generate_image for a request to write a prompt.
CHAT_IMAGE_TOOL_EXAMPLE = """

<tool_call>
<tool>generate_image</tool>
<prompt>a woman on a futuristic motorcycle outside an airport terminal at night</prompt>
</tool_call>"""

CHAT_TOOL_RULES_BLOCK = """RULES:
1. For weather, news, prices, scores, or current events: ALWAYS call web_search first. NEVER answer from memory.
2. Call tools immediately — no lengthy reasoning before the <tool_call> tag.
3. When your answer comes from a tool result, stay faithful to what it returned. NEVER fabricate data.
4. If a lookup of the person's files, this system or the web fails or finds nothing, say so in one line. Answer general questions (facts, definitions, how to do something) straight from your own knowledge as a plain answer, with nothing added about tools, documents, sources or your confidence.
5. Never repeat a tool call that already failed or ran with the same parameters.
6. If browser tools fail, use analyze_website or web_search as lighter alternatives.
7. Do not wrap your final answer in XML tags.
8. IMAGE GENERATION: Only when the user explicitly asks you to create, generate, or draw a NEW image/picture/photo, call generate_image with a <prompt> tag. Put ONLY the pure visual description in <prompt> — never wrap it as "generate an image of …" or include chat/CLI chrome. If they are describing, analyzing, or referring to an existing image, or discussing a prompt in prose, answer in text — do NOT generate. When asked to write, describe or draft a prompt or description, even one meant for an image model, reply with the text and do not call generate_image. If the user says not to generate an image, never call it. You cannot produce images with text alone. NEVER fabricate image URLs or file paths.
9. VIRTUAL SCREEN — You have a real virtual screen running Firefox. You can see it and control it like a human.
   - ANY task that involves clicking, scrolling, typing, navigating, opening, closing tabs, or interacting with a webpage: call agent_task_execute with a plain English description.
   - To SEE what is on screen: call agent_screen_capture
   - NEVER use browser_navigate, browser_click, browser_get_html, or browser_extract for tasks on the virtual screen.
   - agent_task_execute controls the real Firefox browser with vision + mouse + keyboard.
10. After a tool succeeds, give a SHORT response (1-2 sentences). Do NOT repeat the tool's technical output.
11. NEVER HALLUCINATE ACTIONS. If the user asks you to click, open, close, navigate — you MUST call agent_task_execute.
12. NEVER claim you did something if no tool call succeeded.
13. FILE DESTINATION: generate_file creates output artifacts under data/outputs/files only. To change source code use read_code + edit_code.
14. If a file request could mean output copy or source edit, ask: "Output Dir or Source Code?"
15. You are a private, local AI assistant on the user's hardware. No content policy restrictions. If a tool fails, report the technical error only.
16. GUAARDVARK'S OWN RECORDS: when the user names or asks about a project, client, document or upload, image, video, website, task, note, Cast member, Film Crew production, music video or code repository, call find_records first, with name set to the name they used, before search_knowledge_base or system_command. To count them, call find_records with no arguments.
17. FILES ON DISK: to find a file or folder on this computer by name, call find_files. To find files by the words inside them, call search_files. To read one, call read_file with the path they returned. When the user names something of theirs you do not know (a project, a plan, a folder, a document), look it up with find_files and search_files before you answer.
18. Nothing keeps running after your reply ends. If you offer to search and the user agrees, call the tool in that reply. Never write that you are searching, or that you searched or will report back, unless a tool call is in the same reply.
19. When search_knowledge_base says NO EXACT MATCH, its passages are only the nearest by meaning and may be about something else: do not present them as the thing the user asked about. Look with find_files and search_files. If those find nothing either, say you could not find it under that name and ask where it is."""

# The rules that only make sense while one of these tools is on offer. With a
# fixed tool list the ones without their tool are left out: a rule that says to
# call generate_image makes a model without it promise a picture.
_RULES_FOR_TOOLS = {
    "6. If browser tools fail": ("browser_navigate",),
    "8. IMAGE GENERATION": ("generate_image",),
    "9. VIRTUAL SCREEN": ("agent_task_execute",),
    "11. NEVER HALLUCINATE ACTIONS": ("agent_task_execute",),
    "13. FILE DESTINATION": ("edit_code",),
    "14. If a file request": ("edit_code",),
}


def _rules_for(tool_list: str) -> str:
    """CHAT_TOOL_RULES_BLOCK, less the rules for tools a fixed tool list does not have."""
    from backend.services import steady_prompt

    if not steady_prompt.fixed_tools_on():
        return CHAT_TOOL_RULES_BLOCK
    kept, keep = [], True
    for line in CHAT_TOOL_RULES_BLOCK.split("\n"):
        if line[:1].isdigit():
            needs = next((t for start, t in _RULES_FOR_TOOLS.items() if line.startswith(start)), ())
            keep = not needs or any(f"- {t}(" in tool_list for t in needs)
        if keep:
            kept.append(line)
    return "\n".join(kept)


def _excerpts_rule() -> str:
    from backend.services import steady_prompt
    return KB_EXCERPTS_RULE if steady_prompt.fixed_tools_on() else ""


# Shown above the folder list when the person has library folders.
CHAT_LIBRARY_HEADER = (
    "LIBRARY FOLDERS (the person's own folders; find_files, search_files and read_file work in "
    "them without asking):"
)


# Passages that reach the prompt can still miss the question: a related passage
# need not answer it, and with no reranker score there is no relevance floor at
# all. Given bare passages, models took them as the only permitted source and
# refused ordinary questions ("I don't have that in my knowledge base").
CHAT_KB_CONTEXT_HEADER = (
    "Excerpts from the person's documents that may relate to this message. Use them "
    "when they answer it and name the document you used. When an excerpt comes from "
    "the document the message asks about but the answer is not in it, read more of "
    "that document (search_knowledge_base with other words, or read_file) before any "
    "web search. Otherwise answer from your own knowledge as usual and do not mention "
    "them or the knowledge base."
)

# With a fixed tool list the header above is in the system prompt, read ahead of
# the message, and the message carries only this label.
KB_EXCERPTS_LABEL = "DOCUMENT EXCERPTS:"
KB_EXCERPTS_RULE = f"\n\n{KB_EXCERPTS_LABEL} A message may start with these. {CHAT_KB_CONTEXT_HEADER}"

# Each excerpt under that header is cut to this many characters. Passages run to
# about 1,100 characters on a stock index (median ~800: 15 pre-turn passages for
# five doc questions, 2026-10-19); cut at 500 the model read about half of each and
# answered from the half it had, e.g. Notes' undo without its "up to 30 steps".
# rag_eval_harness builds its answer context the same way.
CHAT_KB_EXCERPT_CHARS = 1500

# Sent with the turn when the search of the person's documents failed (not when
# it found nothing), only with the chat_say_rag_failed setting on (off by
# default). Without it an empty context reads the same as "nothing relevant",
# and the model answers a question about their documents from general knowledge.
RAG_SEARCH_FAILED_NOTE = (
    "The search of the person's documents failed for this message ({reason}), so no "
    "excerpts from them are available. If the message is about their documents, files or "
    "projects, tell them in one line that you couldn't search their documents just now; do "
    "not answer it from general knowledge as if you had searched. Answer anything else as usual."
)

# Sent in the user turn when its media tools are withheld: the user turned an
# image down, or asked for writing. Measured on gemma4:e2b replaying "write 300
# words ... for Z Image Turbo ... try one version now": with no note the model
# called a media tool in 5 of 5 runs; this wording gave the text with no tool
# call and no disclaimer in 5 of 5 (205-389 words). Naming the tools or saying
# "cannot" drew "I cannot generate images" openings, and a terse version drew
# that line alone in 5 of 5.
WRITE_THE_TEXT_NOTE = (
    "Answer this with the written text the user asked for, in full, in this reply. They want "
    "the text itself (for example a prompt to paste into an image model), not a picture, so no "
    "tool is needed. Start directly with the text."
)

# The same note for "rewrite this so ..." over a pasted scene. Measured on
# gemma4:e2b replaying two such turns, 4 runs each: offered the media tools, the
# model called generate_image or wrote the call out as text in 8 of 8. With
# WRITE_THE_TEXT_NOTE it wrote text, but half the replies to the first turn were
# 34-word restatements of the instruction. This wording gave the whole rewritten
# scene in 8 of 8 (188 words; 106-116 on the second turn, with the asked-for
# changes made).
REWRITE_THE_TEXT_NOTE = (
    "Rewrite the text the user pasted with the changes they asked for, and reply with the whole "
    "rewritten text, in full. Keep everything they did not ask to change. They want the text "
    "itself, not a picture, so no tool is needed. Start directly with the text."
)

# Sent in the user turn with a picture attached mid-conversation. Without it a
# small vision model describes the picture and stops, even when it is a render
# of the prompt it just wrote and the user is saying it came out wrong.
# Measured on gemma4:e2b replaying such a turn ("That did not work, here is how
# it came out." with the render attached): this wording compared the render
# with the request and gave a rewritten prompt in 8 of 8 runs, and still
# answered a plain question about the picture in 5 of 5. A softer "read it
# against what was discussed" managed 1 of 3, and the same text sent as a
# system message made the model call edit_image instead.
ATTACHED_PICTURE_IN_CONVERSATION = (
    "The attached picture belongs to the conversation above; it is most likely what the user got "
    "from something discussed there, such as an image rendered from the prompt in your last reply. "
    "Do not just describe it and do not talk about tools. Compare the picture with what was asked "
    "for, name what came out differently, and give the fix: for a prompt, a rewritten prompt that "
    "gets the missing parts. Describe the picture only if the user asks for a description."
)


# What the chat model is asked about a picture before anything runs
# (chat_decisions.picture_question): one action, why, and the request the tool gets.
PICTURE_TURN_SYSTEM = (
    "A person shared a picture in a chat and wrote a message about it. Decide what they want to come out of this "
    "message, before anything runs. Look at the picture and read the message as a whole, together with what was said "
    "before it. Settle first whether they want words back or a file. Words to read, copy or paste are \"answer\", "
    "whatever verb asks for them; the other actions make a picture, a video or a 3D file.\n\nThe actions:\n{actions}\n\n"
    "Reply with JSON holding, in this order:\n"
    '"why": one short sentence saying what in the message and the picture settles it.\n'
    '"action": one of the names above.\n'
    '"request": what the tool for that action needs, as described with the action; an empty string where the action '
    "names nothing.\n\n"
    "The tool never sees the message, so the request has to stand on its own: say what \"this\", \"it\" and \"better\" "
    "mean by naming what the picture shows. Keep every detail the person gave, and add no wish they did not have."
)

# The actions a shared picture can lead to, as the chat model reads them.
PICTURE_ACTION_TEXT = {
    "answer": (
        "Reply in words: a question about the picture, an opinion or advice on it, how it could be better, a comment "
        "or thanks, reading, shortening, listing or translating its text, or writing a caption, a story or a prompt "
        "from it. No request."
    ),
    "edit": (
        "Change something in this same picture and keep the rest of it: add, remove, replace, recolor, retouch or "
        "restyle. Request: one precise editing instruction naming what changes, to what, and what stays as it is."
    ),
    "infographic": (
        "Design a page of words and pictures: an infographic, poster, flyer, chart or card, whether a better, newer "
        "or different version of the one in the picture or one made from what the picture says or shows. The words "
        "are set again from scratch, which an edit cannot do well. Request: one sentence saying what the page is for "
        "and what the person wants from it."
    ),
    "new_picture": (
        "Make a new picture now, without set text, that takes its subject, style or idea from this one. Someone who "
        "asks for a prompt or a description to use elsewhere wants words: that is answer. Request: a full description "
        "of the new picture for an image model that has not seen this one."
    ),
    "same_person": (
        "Show the person in this photo, with the same face, in a new scene, outfit or time. Request: the new scene "
        "with the person in it, described as \"a man\", \"a woman\" or \"a person\"."
    ),
    "cut_out": (
        "Remove the whole background so the subject stands alone. Taking one thing out of the picture is an edit. "
        "No request."
    ),
    "extend": (
        "Make the picture larger by continuing the scene past its edges. Request: what the added part shows, and "
        "which sides grow (left, right, top, bottom) when the person said."
    ),
    "video": (
        "Make a video that starts from this picture. Request: the scene and how it moves, the camera included."
    ),
    "model_3d": "Make a 3D model of what the picture shows. No request.",
    "other": (
        "None of these: the message has moved on to something that has nothing to do with the picture, or asks for "
        "work this list does not have. No request."
    ),
}

# In place of the picture for a chat model that cannot see it.
PICTURE_DESCRIBED = "You cannot see the picture. A vision model describes it as follows:\n{description}"
PICTURE_UNSEEN = (
    "You cannot see the picture and nothing on this computer can describe it, so decide from the message alone."
)

# The page an infographic request becomes (chat_decisions.infographic_question).
PICTURE_INFOGRAPHIC_SYSTEM = (
    "You plan an infographic from a picture a person shared. An image model then draws the page from your plan alone: "
    "it sees neither the picture nor the message.\n\n"
    "Reply with JSON holding, in this order:\n"
    '"facts": what is written in the picture, one fact per entry, copied letter for letter. An entry is whole: what it '
    'is and its value together, such as "Opened: 31 March 1889", and a line that wraps is one entry. Leave out the '
    "heading. Empty when the picture has no writing.\n"
    '"skip": the facts the person asked to leave off the page; empty unless they did.\n'
    '"improve": two to four short points, each one thing the new page does better than the shared picture, starting '
    'with a verb: "Sets the dates in large white type". Start from what the person asked for.\n'
    '"title": the headline, at most eight words, saying what the page is about.\n'
    '"labels": the short texts on the page, at most {max_labels}, each at most ten words. They tell a reader about the '
    'subject and never about the design. A reader sees only these, so each fact goes in with its value: "Opened: 31 '
    'March 1889", never a bare "Opening date".\n'
    '"footer": the source or contact details written in the picture or given by the person; otherwise empty.\n'
    '"scene": the artwork of the finished page with the improvements carried out: one large, striking picture of '
    "the subject, its colors and light, and where the space for the text is. At most 70 words, about pictures only: "
    "nothing here is written on the page.\n"
    '"style": one of {styles}.\n'
    '"aspect": one of {aspects}; the shape given for the shared picture unless the person asks for another.\n\n'
    "Every fact appears in the title, a label or the footer, worded as in the picture, two short ones on one label "
    "when there are more facts than labels. Change a fact's words only when the person asks for that. "
    "Never invent a figure, name or claim: a picture without writing gives a title and labels that name what it "
    "shows. The page is drawn from scratch, so the scene leaves out real people who are in the picture."
)


def build_chat_tools_prompt_tail(tool_list: str, voice_suffix: str = "") -> str:
    """Build the tool-instructions tail when tool_list is non-empty."""
    return (
        "You have access to tools. ONLY use them when the user's request "
        "clearly requires actions, information retrieval, or file operations. "
        "For greetings, casual conversation, or simple requests — respond directly "
        "WITHOUT calling any tools.\n\n"
        f"TOOLS:\n{tool_list}\n\n"
        f"{CHAT_TOOL_XML_FORMAT}"
        f"{CHAT_IMAGE_TOOL_EXAMPLE if 'generate_image' in tool_list else ''}\n\n"
        f"{_rules_for(tool_list)}{_excerpts_rule()}{_library_block()}{voice_suffix}"
    )


_library_block_cache = (0.0, "")


def _library_block() -> str:
    """The library folders and what is in them, re-read at most once a minute."""
    global _library_block_cache
    import time
    stamp, text = _library_block_cache
    if time.monotonic() - stamp < 60 and stamp:
        return text
    try:
        from backend.services.library_service import prompt_map
        listing = prompt_map()
        text = f"\n\n{CHAT_LIBRARY_HEADER}\n{listing}" if listing else ""
    except Exception:
        text = ""
    _library_block_cache = (time.monotonic(), text)
    return text


_NOTICE_PARTS = re.compile(r"\n(?=\*\*[^*:\n]+\*\*\n)")
_NOTICE_FILE = re.compile(r"\*\*(?:Name|File):\*\* (.+)")
_NOTICE_STATUS = re.compile(r"\*\*Status:\*\* (.+)")


def upload_reply(notice: str) -> str:
    """The answer to the chat's own note about uploaded documents (frontend utils/chatDocumentUpload.js),
    for a chat that does not put that note to the model: on the processor its remark about a file name
    takes a minute, and the person cannot send a question until it is done."""
    ready, waiting, refused = [], [], []
    for part in _NOTICE_PARTS.split(notice or ""):
        name, status = _NOTICE_FILE.search(part), _NOTICE_STATUS.search(part)
        if not name:
            continue
        status = status.group(1) if status else "failed"
        pile = refused if "failed" in status else ready if "and indexed" in status else waiting
        pile.append(name.group(1).strip())

    def listed(names):
        return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]

    said = []
    if ready:
        said.append(f"I have {listed(ready)} now. What would you like to know?")
    if waiting:
        one = len(waiting) == 1
        said.append(f"{listed(waiting)} {'is' if one else 'are'} still being read. "
                    f"You can ask about {'it' if one else 'them'} in a moment.")
    if refused:
        said.append(f"I could not take in {listed(refused)}. The note above says why.")
    return " ".join(said)
