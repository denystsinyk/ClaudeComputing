# Validate generated problems before publication

**Status:** Historical. Learner-driven generation is outside the catalog-only MVP. The isolated validation check now supports [team-authored packages](../problem-package.md).

Generated code and tests may be syntactically valid yet give a learner an already-solved or impossible exercise. We publish a private generated problem only after the isolated runner confirms that the starter files collect tests and have a real failing assertion, while the reference implementation passes both visible and hidden tests. One automatic repair is allowed before failure. This increases OpenAI usage and generation latency, but avoids making obviously broken exercises available to learners. It does not prove that the written requirements are logically correct.
