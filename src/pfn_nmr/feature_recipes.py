"""Dispatch built-in feature recipes without changing the historical encoder."""
import hashlib
from pathlib import Path
from . import adaptive_features as quantile
from . import manual_features as manual

IMPLEMENTATION_SHA=hashlib.sha256((Path(__file__).read_text(encoding='utf-8')+quantile.IMPLEMENTATION_SHA+manual.IMPLEMENTATION_SHA).encode()).hexdigest()
def implementation(value):return manual if isinstance(value,dict) and value.get('kind')==manual.KIND else quantile
def configuration(value):return implementation(value).configuration(value)
def maximum_columns(value):return implementation(value).maximum_columns(value)
def fit(records,config):return implementation(config).fit(records,config)
def validate_state(protocol):return implementation(protocol).validate_state(protocol)
def transform(records,protocol):return implementation(protocol).transform(records,protocol)
def supports(entry,targets,config):
    if entry.get('fragment_preparation',{}).get('context_per_sign'):
        return False
    limit=16 if entry.get('target_kind')=='multilabel' else 160
    return entry.get('entity','molecule')=='molecule' and (config['kind']==manual.KIND or len(targets)<=limit)
