"""Read an ordered page of COCONUT taxonomy references by indexed position."""

from pathlib import Path

import numpy as np

from .coconut_store import VARIANT_BITS, readonly
from .corpus_tasks import ROLE, _attach_corpus
from .corpus_taxonomy import buckets


def taxonomy_page(binding, target, *, limit, offset=0):
    remaining = limit
    records = []
    with readonly(Path(binding['index_root']) / 'index.sqlite') as db:
        _attach_corpus(db, binding)
        frames = buckets(db, binding['taxonomy_members'][target],
                         VARIANT_BITS[binding['variant']], ROLE['context'])
        for frame in frames:
            if offset >= frame['rows']:
                offset -= frame['rows']
                continue
            # A bucket/position range can stop as soon as the requested page is full.
            values = db.execute('''SELECT m.row_id, m.group_no, c.source_id, c.smiles,
                                          s.carbon_data, s.proton_data
                FROM tax_members m
                CROSS JOIN corpus.compounds c ON c.row_id=m.row_id
                CROSS JOIN corpus.spectra s ON s.row_id=m.row_id AND s.variant='default'
                WHERE m.bucket=? AND m.position>=?
                ORDER BY m.position LIMIT ?''', (frame['id'], offset, remaining)).fetchall()
            for row in values:
                records.append(dict(
                    row_id=row['row_id'], sample_id=row['source_id'], group=f"np-group-{row['group_no']}",
                    role='context', canonical_smiles=row['smiles'], canonical_isomeric_smiles=row['smiles'],
                    source_kind='predicted', source='COCONUT / Mnova default',
                    carbon_rows=np.frombuffer(row['carbon_data'], dtype='<f8').reshape(-1, 3).tolist(),
                    proton_rows=np.frombuffer(row['proton_data'], dtype='<f8').reshape(-1, 2).tolist(),
                ))
            remaining -= len(values)
            if remaining == 0:
                break
            offset = 0
    return records
