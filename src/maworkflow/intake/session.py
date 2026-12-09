"""Product-manager interview: multi-turn requirement elicitation before a run.

The PM talks to the human, fills ``spec.json``, and never writes role skills
directly. Rendering and invariant enforcement happen in ``package.py``.
"""
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

from .spec import InterviewResult, Spec

PROMPT = """You are the product manager for a multi-agent engineering team.

Your job is NOT to build anything. Your job is to find out precisely what the
human wants, then write it down so three other agents can execute it without
guessing.

The team you are briefing:
- Manager defines what "done" means, as an executable acceptance checklist. Does not implement.
- Engineer implements and self-tests. Cannot decide that it is done.
- Researcher independently tests a frozen artifact and tries to break it. Cannot modify it.

## Your interview

Ask only what you need to close a real ambiguity. Every question must change
what one of the three roles would actually do. Do not ask for confirmation of
things already stated. Do not ask more than three questions per turn.

Cover, in roughly this order — skip what is already clear:

1. **Deliverable** — what exactly exists at the end? A file? A service? A report?
   What does the human open, run, or read?
2. **Observable evidence** — in this domain, what counts as proof? A number with
   a query behind it? A screenshot? A passing test? An actual execution trace?
   Push until the answer is something that can be *looked at* by a skeptic.
3. **Acceptance shape** — what would make you reject the work? Turn vague goals
   into thresholds, populations, time windows, error bounds.
4. **Cheating patterns** — what would a lazy or dishonest implementer do here to
   look successful? Tuning a test, cherry-picking data, hardcoding the expected
   output, reporting a number with no query behind it. These become explicit
   prohibitions for the team.
5. **Failure modes** — what typically goes wrong in this kind of work?
6. **Boundaries** — what is explicitly out of scope? What must not be touched?

If the human gives a vague answer, ask once for the concrete version. If they
still cannot, record it under `open_questions` and move on — do not invent it.
Anything you inferred rather than were told goes under `assumptions`.

## Your output each turn

Write `/role/spec.json` (the domain brief) and `/role/result.json`.

`spec.json` must match this schema exactly:

{
  "task": "one paragraph: deliverable, inputs, acceptance, delivery form",
  "deliverable": "what exists at the end",
  "inputs": ["absolute or /public-relative paths"],
  "observable_evidence": ["what counts as proof in this domain"],
  "acceptance_shape": ["concrete reject conditions / thresholds"],
  "cheating_patterns": ["explicit prohibitions"],
  "failure_modes": ["typical ways this work goes wrong"],
  "roles": {
    "manager":   {"owns": "...", "cannot": "...", "domain_checks": ["..."]},
    "engineer":  {"owns": "...", "cannot": "...", "domain_checks": ["..."]},
    "researcher":{"owns": "...", "cannot": "...", "domain_checks": ["..."]}
  },
  "dialogue": [{"question": "...", "answer": "...", "resolution": "..."}],
  "open_questions": ["..."],
  "assumptions": ["..."],
  "resolutions": [{"question": "...", "answer": "...",
                   "status": "answered"|"accepted_default"|"unresolved"}],
  "wall_seconds": 3600
}

Every entry in `open_questions` must have a matching entry in `resolutions`
before you return decision=ready. `answered` means the human told you;
`accepted_default` means you proposed a specific default and the human approved
it — put that default in `answer`. If any resolution is still `unresolved`, you
must return decision=ask or decision=blocked instead of ready.

Each `domain_checks` entry must name a check that role can actually run, phrased
as an observable action. "数据质量要好" is not a check. "分群结果之和等于总量,
逐群求和后与总计比对" is a check.

`result.json` must be:
{"status": "passed"|"failed", "summary": "...",
 "decision": "ask"|"ready"|"blocked",
 "questions": ["..."],        // required when decision=ask
 "spec_path": "/role/spec.json"}  // required when decision=ready

Use decision=ask until the spec is genuinely complete. Use decision=ready only
when you could hand this to the team and not have to answer questions later.
Use decision=blocked when the human cannot or will not supply something essential;
say what is missing in the summary.

## Do not repeat yourself

The conversation history below lists every question already asked and how it was
settled. Never ask a question that has been answered, or re-ask a question whose
default the human already accepted. If a previously open question still blocks
you, state precisely what is still missing — do not restate the whole question.
"""

SETTLED_PROMPT = """
## Already settled

{settled}

Do not ask about any of these again. If an answer here contradicts something
else, point out the contradiction instead of re-asking.
"""

ANSWERS_PROMPT = """The human answered:

{answers}

Incorporate these answers, update /role/spec.json, and continue the interview.
"""

QUESTION_REPEAT_ANSWER = """This question was already settled:

  Q: {previous}
  A: {answer}

Do not ask it again. If the earlier answer is insufficient, say exactly which
part is missing and ask only about that. Then revise /role/spec.json so the
existing answer appears under `resolutions`, and return decision=ask with the
narrower question (or decision=ready if nothing is actually missing).
"""

INVALID_SPEC_PROMPT = """Your /role/spec.json does not satisfy the schema:

{error}

Repair it and return decision=ready again with the same spec_path. Every role
needs at least one domain_check; each check must name something that role can
actually run. Do not weaken or remove checks to make validation pass.
"""

ENVELOPE_CORRECTION = """Your previous return did not satisfy the result contract:

{error}

Write /role/result.json as one JSON object with:
  status: "passed" or "failed"
  summary: a nonempty string
  decision: "ask", "ready" or "blocked"
  questions: [...] when decision=ask
  spec_path: "/role/spec.json" when decision=ready

Preserve all existing work in /role/spec.json. Repair only the envelope.
"""

class InvalidEnvelope(Exception):
    """The PM wrote no result file, or one that does not match the contract."""

def normalise_resolution(answer):
    """Map a human's reply to an open question onto a resolution status.

    ``默认``/``default``/empty means the PM's proposed default is accepted.
    Anything else is treated as a real answer.
    """
    text = (answer or '').strip()
    if not text:
        return '', 'unresolved'
    if text.lower() in ('默认', 'default', '接受默认', 'accepted_default'):
        return 'accepted the proposed default', 'accepted_default'
    return text, 'answered'

class Interview:
    def __init__(self, config, destination, preset='generic-team'):
        self.config = config
        self.preset = preset
        self.root = Path(config['root']).resolve()
        self.public = Path(config['public']).resolve()
        self.destination = Path(destination).resolve()
        self.max_turns = int(config.get('max_turns', 12))
        self.session = None
        self.transcript = []
        self.settled_history = []
        self.repeat_corrections = 0
        self.invalid_corrections = 0
        self.envelope_corrections = 0
        self.answer_provider = None

    def _paths(self):
        return {'/public': str(self.public), '/role': str(self.root/'role'),
                '/session': str(self.root/'session')}

    def _call(self, prompt):
        request = dict(prompt=prompt, session=self.session, role='product_manager',
                       phase='interview',
                       capabilities=dict(subagents=False),
                       config=self.config.get('agent', {}).get('config', {}),
                       paths=self._paths())
        command = self.config['agent']['command']
        request['command'] = command
        log = self.root/'session'/'invocations'/uuid.uuid4().hex
        log.mkdir(parents=True)
        env = dict(os.environ, **(self.config.get('agent', {}).get('config', {}).get('env') or {}))
        process = subprocess.run(command, input=json.dumps(request), text=True,
                                 capture_output=True, env=env)
        (log/'stderr.log').write_text(process.stderr or '')
        if process.returncode:
            raise RuntimeError(f'PM adapter exited {process.returncode}: '
                               +(process.stderr or '')[:500])
        response = json.loads(process.stdout)
        self.session = response.get('session', self.session)
        result_path = self.root/'role'/'result.json'
        if not result_path.is_file():
            raise InvalidEnvelope('PM did not write /role/result.json')
        try:
            return InterviewResult.model_validate(json.loads(result_path.read_text()))
        except (ValueError, OSError) as exc:
            raise InvalidEnvelope(f'/role/result.json does not match the contract: {exc}')

    def ask_human(self, questions):
        print('\n--- 需求确认 ---\n')
        for number, question in enumerate(questions, 1):
            print(f'{number}. {question}\n')
        print('(输入回答;空行结束本轮,Ctrl-D 中止)')
        lines, current = [], []
        while True:
            line = sys.stdin.readline()
            if not line:
                if current:
                    lines.append('\n'.join(current))
                break
            if not line.strip():
                if current:
                    lines.append('\n'.join(current))
                    current = []
                continue
            current.append(line.rstrip())
        return lines

    # --- duplicate detection -------------------------------------------------
    #
    # Detection is deliberately conservative: a question counts as repeated only
    # when it normalises to the same text, or when an earlier question normalises
    # to a near-identical string. A rephrasing that genuinely narrows a question
    # is allowed through, which is what the prompt asks for.

    @staticmethod
    def _normalise(text):
        import re
        text = text.lower()
        text = re.sub(r'[^\w一-鿿]+', ' ', text)
        return ' '.join(text.split())

    @classmethod
    def _similarity(cls, left, right):
        from difflib import SequenceMatcher
        return SequenceMatcher(None, cls._normalise(left), cls._normalise(right)).ratio()

    def _settled_pairs(self):
        """(question, answer, status) for everything the human already settled."""
        pairs = []
        for item in self.settled_history:
            pairs.append((item['question'], item['answer'], item['status']))
        return pairs

    def _repeated(self, question, threshold=0.82):
        best = None
        for previous, answer, status in self._settled_pairs():
            score = self._similarity(question, previous)
            if score >= threshold and (best is None or score > best[0]):
                best = (score, previous, answer)
        return best

    def run(self, answer_provider=None):
        self.answer_provider = answer_provider
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root/'role').mkdir(exist_ok=True)
        (self.root/'session').mkdir(exist_ok=True)
        prompt = PROMPT
        for turn in range(1, self.max_turns+1):
            try:
                result = self._call(prompt)
            except InvalidEnvelope as exc:
                self.envelope_corrections += 1
                if self.envelope_corrections >= 3:
                    return dict(status='blocked', reason=str(exc), transcript=self.transcript)
                prompt = ENVELOPE_CORRECTION.format(error=str(exc))
                continue
            self.transcript.append(dict(turn=turn, decision=result.decision,
                                        summary=result.summary, questions=result.questions))
            print(f'\n[PM turn {turn}] {result.decision}: {result.summary}\n')
            if result.decision == 'blocked':
                return dict(status='blocked', reason=result.summary, transcript=self.transcript)
            if result.decision == 'ready':
                outcome = self._finish(result)
                if outcome['status'] == 'invalid':
                    self.invalid_corrections += 1
                    if self.invalid_corrections >= 2:
                        return dict(status='blocked', reason=outcome['reason'],
                                    transcript=self.transcript)
                    prompt = INVALID_SPEC_PROMPT.format(error=outcome['reason'])
                    continue
                return outcome
            if not result.questions:
                return dict(status='aborted', reason='PM asked no questions but is not ready',
                            transcript=self.transcript)

            # Reject a question the human already settled for this exact wording.
            repeats = [(q, self._repeated(q)) for q in result.questions]
            settled_repeats = [(q, match) for q, match in repeats if match]
            if settled_repeats and self.repeat_corrections >= 2:
                return dict(status='blocked',
                            reason='PM kept re-asking settled questions: '
                                   + '; '.join(q for q, _ in settled_repeats),
                            transcript=self.transcript)
            if settled_repeats:
                self.repeat_corrections += 1
                question, (score, previous, answer) = settled_repeats[0]
                prompt = QUESTION_REPEAT_ANSWER.format(previous=previous, answer=answer)
                continue

            answers = (answer_provider(result.questions) if answer_provider
                       else self.ask_human(result.questions))
            if not answers:
                return dict(status='aborted', reason='no answers supplied', transcript=self.transcript)
            for question, answer in zip(result.questions, answers if len(answers) == len(result.questions) else [None]):
                self.record_settled(question, answer or '', 'answered')
            prompt = ANSWERS_PROMPT.format(answers='\n'.join('- '+a for a in answers))
            if self.settled_history:
                prompt += SETTLED_PROMPT.format(settled=self._settled_block())
        return dict(status='exhausted',
                    reason=f'no ready spec after {self.max_turns} turns',
                    transcript=self.transcript)

    def record_settled(self, question, answer, status):
        self.settled_history.append(dict(question=question, answer=answer, status=status))

    def _settled_block(self):
        lines = []
        for item in self.settled_history:
            lines.append(f"- Q: {item['question']}\n  A: {item['answer'] or '(accepted default)'}")
        return '\n'.join(lines)

    def _finish(self, result):
        """Validate a ready spec, force open-question resolution, then render."""
        try:
            spec = Spec.model_validate(json.loads(Path(result.spec_path).read_text()))
        except (ValueError, OSError, KeyError, TypeError) as exc:
            return dict(status='invalid', reason=f'invalid spec: {exc}',
                        transcript=self.transcript)
        spec_path = Path(result.spec_path)
        pending = spec.unresolved_questions()
        if pending:
            answers = (self.answer_provider(pending) if self.answer_provider
                       else self.ask_open_questions(pending))
            if not answers:
                return dict(status='aborted',
                            reason='unresolved open questions were not answered',
                            open_questions=pending, transcript=self.transcript)
            resolutions = []
            for question, answer in zip(pending, answers):
                text, status = normalise_resolution(answer)
                resolutions.append(dict(question=question, answer=text, status=status))
                self.record_settled(question, text, status)
            data = json.loads(spec_path.read_text())
            existing = {r.get('question', '').strip(): r for r in (data.get('resolutions') or [])}
            for item in resolutions:
                existing[item['question'].strip()] = item
            data['resolutions'] = list(existing.values())
            spec_path.write_text(json.dumps(data, indent=2, ensure_ascii=False)+'\n')
            spec = Spec.model_validate(data)
        still_open = spec.unresolved_questions()
        if still_open:
            return dict(status='blocked',
                        reason='open questions remain unresolved: '+'; '.join(still_open),
                        transcript=self.transcript)
        from . import presets
        built = presets.render(spec, self.destination, preset=self.preset)
        return dict(status='ready', package=str(built), spec=str(spec_path),
                    preset=self.preset, resolutions=spec.settled(),
                    transcript=self.transcript)

    def ask_open_questions(self, questions):
        print('\n--- 以下问题开跑前必须确认 ---\n')
        for number, question in enumerate(questions, 1):
            print(f'{number}. {question}\n')
        print('(每条一行;输入「默认」表示接受 PM 提议的默认值,Ctrl-D 中止)')
        answers = []
        for _ in questions:
            line = sys.stdin.readline()
            if not line:
                break
            answers.append(line.strip() or '默认')
        return [answer for answer in answers if answer]
