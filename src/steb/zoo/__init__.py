"""Bug zoo: reproducible errors with known fixes, used to build a memory and a benchmark.

The zoo lives in ``eval/bug_zoo``: small scripts that crash on purpose, each with a fixed
version and a reference fix note. This package turns them into

    * a personal memory (``build_memory``), as if a developer had hit and fixed each bug;
    * a question set in the format of the course labs (``build_questions``): the same bugs
      seen again from a different machine, a different line, a renamed function;
    * a retrieval benchmark dataset (``build_benchmark_dataset``) for
      :mod:`steb.retrieval.benchmark`.
"""
