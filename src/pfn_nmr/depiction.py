"""Chemical SVGs for the interactive workspace."""

from rdkit.Chem.Draw import rdMolDraw2D
from rdkit import Chem


INK = (0.12, 0.14, 0.18)
ATOM_PALETTE = {
    6: INK,
    7: (0.12, 0.30, 0.65),
    8: (0.65, 0.10, 0.16),
    9: (0.12, 0.40, 0.26),
    15: (0.57, 0.26, 0.09),
    16: (0.50, 0.33, 0.05),
    17: (0.12, 0.40, 0.26),
    35: (0.51, 0.23, 0.13),
    53: (0.39, 0.24, 0.53),
}
HIGHLIGHT = (0.95, 0.79, 0.47)

BUILTIN_ILLUSTRATIONS = {
    'builtin.benzene': ('c1ccccc1', 'c1ccccc1'),
    'builtin.ester': ('[CX3](=[OX1])[OX2][#6]', '[1*]C(=O)O[2*]'),
    'builtin.ether': ('[#6][OX2][#6]', '[1*]O[2*]'),
}


def draw_target(definition):
    from .chemistry import query_from_definition

    illustration = BUILTIN_ILLUSTRATIONS.get(definition.get('id'))
    if illustration and definition['format'] == 'smarts' and definition['expression'] == illustration[0]:
        molecule = Chem.MolFromSmiles(illustration[1])
        labels = {atom.GetIdx(): f'R<sub>{atom.GetIsotope()}</sub>'
                  for atom in molecule.GetAtoms() if atom.GetAtomicNum() == 0}
        return draw(molecule, atom_labels=labels)
    return draw(query_from_definition(definition))


def draw(molecule, occurrence=None, width=480, height=300, *, atom_labels=None):
    drawer = rdMolDraw2D.MolDraw2DSVG(width, height)
    options = drawer.drawOptions()
    scale = min(width, height) / 300
    options.clearBackground = False
    options.padding = 0.12
    options.fixedBondLength = 128 * scale
    density_scale = min(1, 6 / max(1, molecule.GetNumAtoms()))
    options.bondLineWidth = (3.4 + 2 * density_scale) * scale
    options.maxFontSize = round(46 * scale)
    if molecule.GetNumAtoms() <= 2:
        options.fixedFontSize = round(48 * scale)
    options.singleColourBonds = True
    options.singleColourWedgeBonds = True
    options.setSymbolColour(INK)
    options.setQueryColour(INK)
    options.updateAtomPalette(ATOM_PALETTE)
    options.highlightBondWidthMultiplier = 4
    options.highlightRadius = 0.22
    options.standardColoursForHighlightedAtoms = True

    for atom in molecule.GetAtoms():
        if atom.HasQuery() and atom.GetAtomicNum() > 0:
            if atom.GetDegree() > 1 and atom.GetSmarts() in ('C', 'c', '[#6]'):
                # Use skeletal vertices for ordinary internal carbon atoms.
                options.atomLabels[atom.GetIdx()] = ''
                continue
            hydrogens = atom.GetNumExplicitHs()
            charge = atom.GetFormalCharge()
            label = atom.GetSymbol()
            if hydrogens:
                label += "H" + (str(hydrogens) if hydrogens > 1 else "")
            if charge:
                label += (str(abs(charge)) if abs(charge) > 1 else "") + ("+" if charge > 0 else "-")
            options.atomLabels[atom.GetIdx()] = label
    for index, label in (atom_labels or {}).items():
        options.atomLabels[index] = label

    occurrence = occurrence or {}
    atoms = occurrence.get("atom_ids", [])
    bonds = occurrence.get("bond_ids", [])
    drawer.DrawMolecule(
        molecule, highlightAtoms=atoms, highlightBonds=bonds,
        highlightAtomColors={index: HIGHLIGHT for index in atoms},
        highlightBondColors={index: HIGHLIGHT for index in bonds},
    )
    drawer.FinishDrawing()
    return drawer.GetDrawingText()
