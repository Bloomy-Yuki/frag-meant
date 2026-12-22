"""frag-meant: break source code into reviewable markdown fragments.

The package is split by concern:

- ``languages``  which files we understand and how to write a comment in each
- ``parsing``    thin wrapper around tree-sitter / tree-sitter-language-pack
- ``chunker``    turns a syntax tree into units (one .md each) and blocks (one
                 code block + hash each)
- ``markers``    the ``frag:<id>`` comments inside the source: find, strip,
                 insert, verify
- ``deps``       imports, references and the dependency graph between blocks
- ``yamlish``    a small, predictable YAML-subset reader/writer for frontmatter
- ``mdfile``     render and re-read fragment markdown (keeps the prose)
- ``indexes``    README dashboards for the root, folders and files
- ``pipeline``   the ``fragment`` command: orchestrates everything above
- ``checks``     ``todo``, ``validate``, ``status`` and ``find``
"""

__version__ = "0.1.0"
FORMAT_VERSION = 1
