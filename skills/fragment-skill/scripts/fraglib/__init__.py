"""frag-meant: break source code into reviewable markdown fragments.

The package is split by concern:

- ``languages``  which files we understand and how to write a comment in each
- ``parsing``    thin wrapper around tree-sitter / tree-sitter-language-pack
- ``chunker``    turns a syntax tree into units (one .md each) and blocks (one
                 code block + hash each)
- ``markers``    the ``frag:<id>`` comments inside the source: find, strip,
                 insert, verify
- ``deps``       imports, references and the dependency links between blocks
- ``store``      what earlier runs left behind; gives blocks their hash back
- ``yamlish``    a small, predictable YAML-subset reader/writer for frontmatter
- ``mdfile``     the fragment page format: render it, read it back
- ``render``     builds all pages and READMEs, carrying over the prose
- ``indexes``    layout of the README dashboards
- ``pipeline``   the ``fragment`` and ``strip`` commands
- ``checks``     ``todo``, ``validate``, ``status`` and ``find``
- ``graph``      the 3D graph page: collects the links, packs the data
- ``publish``    a GitHub Pages workflow for the graph page
- ``layout``     where each dot of the graph goes (the only part that needs numpy)
- ``viewer/``    the HTML, CSS and JavaScript of the graph page
- ``fill``       writes prose and assessments from JSON into the pages
"""

__version__ = "0.1.0"
FORMAT_VERSION = 1
