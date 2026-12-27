"""
How the tests talk about a language model, and how they never talk to one.

**Below both apps, like the module it is about.** It began in `study/tests/`,
because the reader's dialogue was the first thing to ask a model anything; the
library's identity scan asks the same module now, and a vault test importing a
study test helper would put the dependency arrow the wrong way round in the one
place nobody greps.

**No test in this repository may reach a provider.** A test run that does costs
money, needs a network, and answers differently every time; worse, it passes or
fails depending on whether the machine it runs on happens to have a key, which
makes the suite a statement about the developer's laptop rather than about the
code. That very thing happened once -- a key arrived in the container and a 501
test started getting 200, which means a real request had been sent.

So three pieces, and every study test that touches this surface uses them:

  * `WITHOUT_KEY` / `WITH_KEY` -- the provider's *configured state*, set through
    the real setting, so `providers.has` and `answering.available` run as
    written instead of being patched out. Which of the two a test wants is then
    part of what it is asserting, and not a property of the host.
  * `NoProviderCalls` -- a mixin whose setUp makes building a client raise. A
    test that forgets to stub an answer fails loudly and instantly rather than
    quietly spending a request.
  * `Asked` -- what a stubbed answer recorded: what it was handed, and what it
    gave back. One object for every shape of call, so a test reads
    `self.asked.prompt` whichever one it exercised.
"""

from unittest import mock

from django.test import override_settings

from service import answering

#: No provider configured: the ordinary state of a checkout nobody gave a key to,
#: and what every "says what it needs" test is about.
WITHOUT_KEY = override_settings(PALIMPSEST_PROVIDER_KEYS={})

#: A key, which is never used to reach anything -- every answer in these tests is
#: stubbed. It exists so `available()` answers yes through the real code path.
WITH_KEY = override_settings(
    PALIMPSEST_PROVIDER_KEYS={"openai": "sk-test-not-a-real-key"}
)


class NoProviderCalls:
    """
    Make reaching a provider impossible for the duration of a test.

    Patches the one place a client is built. Every stub in these tests replaces
    a function above that line, so this never gets in their way -- it only
    catches the call nobody meant to make.
    """

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(
            answering,
            "_client",
            side_effect=AssertionError(
                "A test tried to reach a language model. Stub the answer: see "
                "service/tests/provider.py."
            ),
        )
        patcher.start()
        self.addCleanup(patcher.stop)


class Asked:
    """
    A stubbed answer, and a record of what it was asked.

    One object for all three shapes of call -- text, dialogue and fields -- so a
    test reads `self.asked.prompt` whichever endpoint it exercised.
    """

    def __init__(self, answer="The harbour is **quiet**.", fields=None,
                 probabilities=None):
        self.answer = answer
        self.fields = fields or {}
        self.probabilities = probabilities or {}
        self.questions = None
        self.cache_key = None
        self.prompt = None
        self.question = None
        self.instruction = None
        self.exchanges = None
        self.messages = None
        self.model = None
        self.calls = 0

    def question_asked(self, prompt, question, model=None):
        """Stands in for `answer_question`."""
        self.prompt = prompt
        self.question = question
        self.model = model
        self.calls += 1
        return self.answer

    def dialogue_asked(self, prompt, exchanges, question, model=None):
        """Stands in for `answer_dialogue`, messages and all."""
        self.prompt = prompt
        self.exchanges = list(exchanges)
        self.question = question
        self.model = model
        self.calls += 1
        self.messages = [{"role": "system", "content": prompt}]
        for asked, answered in self.exchanges:
            self.messages.append({"role": "user", "content": asked})
            self.messages.append({"role": "assistant", "content": answered})
        self.messages.append({"role": "user", "content": question})
        return self.answer, self.messages

    def fields_asked(self, prompt, instruction, fields, model=None, name="fields"):
        """Stands in for `answer_fields`."""
        self.prompt = prompt
        self.instruction = instruction
        self.model = model
        self.calls += 1
        return {key: self.fields.get(key, f"a {key}") for key in fields}

    def object_asked(self, prompt, instruction, properties, model=None, name="answer"):
        """
        Stands in for `answer_object`.

        `fields` is the answer this stub gives; anything in `properties` it does
        not carry comes back as a value of the right *type*, so a test that only
        cares about one key need not spell out the rest.
        """
        self.prompt = prompt
        self.instruction = instruction
        self.model = model
        self.calls += 1
        empties = {"boolean": False, "number": 0.0, "array": [], "string": ""}
        return {
            key: self.fields.get(key, empties.get(spec.get("type"), ""))
            for key, spec in properties.items()
        }

    def decided(self, subject, questions, model=None, cache_key=None):
        """
        Stands in for `decide`.

        `probabilities` is keyed by question name. A name it does not carry is
        returned as **unanswered**, not as a zero -- which is the distinction the
        real one is careful about and the one a caller most needs to be tested
        against.
        """
        self.prompt = subject
        self.model = model
        self.cache_key = cache_key
        self.questions = list(questions)
        self.calls += 1
        answered, unanswered = {}, []
        for question in self.questions:
            name = question["name"]
            if name in self.probabilities:
                answered[name] = self.probabilities[name]
            else:
                unanswered.append(name)
        return answered, unanswered
