"""Row-based Context selection and advisory runtime notices."""

PROTOCOL_MAX_ROWS = 6400
PERFORMANCE_WARNING_ROWS = 10000
DEFAULT_ROWS = 1536
SOURCE = "PFN-NMR context selection policy"


def validate_limit(value):
    if type(value) is not int or not 0 <= value <= 1000000:
        raise ValueError("每类参考数须为 0 至 1000000 的整数；0 表示全部可用参考")
    return value


def allocate_rows(available, per_class=0):
    """Apply the user's per-class count without reducing the requested total.

    Only counts from the prepared Context index are needed. This neither groups
    nor deduplicates structures and never borrows calibration/evaluation rows.
    The performance threshold is advisory and never changes row selection.
    """
    validate_limit(per_class)
    if any(type(n) is not int or n < 0 for n in available.values()):
        raise ValueError('Context availability must contain nonnegative row counts')
    requested={key:min(count,per_class) if per_class else count for key,count in available.items()}
    return {'counts':requested,'requested_counts':requested,'selected_rows':sum(requested.values()),
            'requested_rows':sum(requested.values()),'max_rows':None,'budget_adjusted':False,
            'warning_threshold_rows':PERFORMANCE_WARNING_ROWS,
            'performance_warning':sum(requested.values())>PERFORMANCE_WARNING_ROWS,
            'shortages':{key:{'requested':per_class,'available':count} for key,count in available.items()
                         if per_class and count<per_class}}


def recommendation(entry, target_count):
    binary = entry.get('target_kind') == 'multilabel' or target_count == 2
    profile = entry.get('reference_profile') or {}
    space = (entry.get('taxonomy') or {}).get('space') or profile.get('space')
    family = ('fragment' if entry.get('target_kind') == 'multilabel' else
              'carbon' if entry.get('entity') == 'carbon_resonance' else
              space if space in ('broad', 'fine') else 'skeleton')
    per_class = 24 if binary or family == 'skeleton' else 200 if family == 'broad' else 50
    return {'version': 'context_rows_v3', 'family': family,
            'per_class': per_class, 'binary_per_class': 24,
            'multiclass_per_class': 200 if family == 'broad' else 50 if family in ('fine', 'carbon', 'fragment') else 24,
            'independent_binary': entry.get('target_kind') == 'multilabel',
            'protocol_max_context_rows': PROTOCOL_MAX_ROWS,
            'protocol_max_classes': 150, 'performance_warning_rows': PERFORMANCE_WARNING_ROWS,
            'default_context_rows': DEFAULT_ROWS,
            'source': SOURCE, 'query_count_policy': 'user_observations'}
