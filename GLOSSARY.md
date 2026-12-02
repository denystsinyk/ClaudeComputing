# Problem Generation

The language used for creating and solving private Python practice exercises in SudoSolver.

## Language

**Problem generator**:
A bounded workflow that creates one **Problem package** from a learner's choices. It is not an ongoing conversation with the learner.
_Avoid_: agent, chat session

**Generation request**:
The learner's selected topic, exercise style, difficulty, target duration, and optional notes for one new problem.

**Exercise style**:
The kind of work a problem asks the learner to do: implementation, debugging, or extending a small provided codebase. Random means the generator selects one of these before creating the problem.

**Problem package**:
A complete exercise containing instructions, editable starter files, visible tests, private hidden tests, and a private reference implementation.

**Starter workspace**:
The editable code initially presented to the learner for a **Problem package**. It is deliberately incomplete or behaviorally incorrect.

**Reference implementation**:
The private working replacement for the **Starter workspace**, used to check that a generated exercise is internally solvable.

**Generated problem**:
A **Problem package** created by the **Problem generator** for one learner. It belongs to that learner and appears in their private library.
