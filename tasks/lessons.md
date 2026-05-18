# Lessons

- When a multi-stage local pipeline is already runnable, continue through the next stages autonomously instead of stopping at "here is the next command." Only pause when blocked by a real external dependency, a risky decision, or a long-running step the user explicitly wants deferred.
