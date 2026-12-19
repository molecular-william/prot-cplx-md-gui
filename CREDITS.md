# Credits and third-party material

- **Martini 3** — Souza et al., *Nature Methods* 2021, <https://doi.org/10.1038/s41592-021-01098-3>.
  The bundled ITP files under `src/prot_cplx/forcefields/martini3/` come from the M3-Lipid-Parameters release and
  retain their Apache-2.0 licence in `src/prot_cplx/forcefields/martini3/LICENSE.txt`.
- **1AFO** — dimeric transmembrane domain of human glycophorin A (NMR, 20 models), RCSB PDB,
  <https://www.rcsb.org/structure/1AFO>. The bundled file is model 1 with the original residue numbering 62–101 and is
  used as a small test input. See `src/prot_cplx/examples/README.md`.
- **GROMACS** — <https://www.gromacs.org> (tested 2026.3, MPI + CUDA build, one rank with `-ntomp 4`).
- **martinize2 / vermouth** — <https://github.com/Martini-Force-Field-Initiative/vermouth> (0.15.0).
- **insane** — <https://github.com/Tsjerk/Insane> (1.2.0).
- **MDAnalysis** — 2.9.0; **mdtraj** — 1.11.2; **numpy**, **scipy**, **Flask**.

The pipeline recipe and scientific caveats were checked by the md-scout and methods-researcher teammates on
2026-12-18; their notes are in `docs/research/`. Those notes include claims and citations that have not been
re-verified here beyond the checks recorded in `docs/HANDOFF.md`.
