"""Verified frozen label spaces; definitions do not imply runnable coverage."""
from __future__ import annotations

import json
from pathlib import Path
from .features import canonical_hash

SOURCE_SHA='3ff8167a34bbee959f697edd8747c4c9e3491f820020f1a423ecfcd4ca76ddd7'
CLASS_SHA={'skeleton':'2717233a99b03d5ac15aca60803652a836ca3219a3381ff97bcbc2524910b70f',
           'broad':'715abdc100c2203dd573d86025f6c512f2d4ce33f0130dc583abdafa4015d0d5',
           'fine':'21957abbf38bdaccb8104c1cdae3a122f99ab2ed8ec85a2d88c15f602c56f968'}


def load_historical_vocabularies(root):
    directory=Path(root)/'configs/libraries'
    files=[directory/'historical_skeleton584.json',directory/'historical_taxonomy8_63.json']
    if not all(p.is_file() for p in files):
        return {'status':'missing','ready_for_inference':False,'reason':'历史词表定义尚未安装；不影响用户自定义任务'}
    try:
        skeleton,taxonomy=[json.loads(p.read_text(encoding='utf-8')) for p in files]
        if any(d['source']['manifest_sha256']!=SOURCE_SHA for d in (skeleton,taxonomy)):raise ValueError('来源manifest SHA不同')
        spaces={'skeleton':skeleton,'broad':taxonomy['broad'],'fine':taxonomy['fine']}
        for kind,count in [('skeleton',584),('broad',8),('fine',63)]:
            classes=spaces[kind]['classes']
            if len(classes)!=count or len(set(classes))!=count or canonical_hash(classes)!=CLASS_SHA[kind] or spaces[kind]['classes_sha256']!=CLASS_SHA[kind]:
                raise ValueError(kind+'词表数量、顺序或校验值不符')
        if skeleton['classes'][0]!='OTHER' or skeleton['other_index']!=0:raise ValueError('OTHER索引不符')
        parents=taxonomy['parent_by_fine_class']
        if not isinstance(parents,dict) or set(parents)!=set(spaces['fine']['classes']):raise ValueError('细类父节点目录不完整')
        if any(parent not in spaces['broad']['classes'] or fine.split('__')[0]!=parent.replace(' ','_') for fine,parent in parents.items()):raise ValueError('父子路径映射不符')
        return {'status':'recovered','source_manifest_sha256':SOURCE_SHA,'class_counts':{'skeleton':584,'broad':8,'fine':63},
                'skeleton':skeleton,'taxonomy':taxonomy,'ready_for_inference':False,
                'reason':'词表已恢复；可执行支持请以已登记参考任务及模型状态为准，新结构的历史骨架标签生成器尚未接入'}
    except (ValueError,TypeError,KeyError) as error:
        return {'status':'invalid','ready_for_inference':False,'reason':'历史词表校验失败：'+str(error)}
