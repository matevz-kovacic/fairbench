"""Read modern and legacy HPOA headers without truncating inline '#'."""
import csv

ALIASES={'#DatabaseID':'database_id','DatabaseID':'database_id','#database_id':'database_id',
    'DiseaseName':'disease_name','Qualifier':'qualifier','HPO_ID':'hpo_id','Reference':'reference',
    'Evidence':'evidence','Onset':'onset','Frequency':'frequency','Sex':'sex','Modifier':'modifier',
    'Aspect':'aspect','Biocuration':'biocuration'}
REQUIRED={'database_id','qualifier','hpo_id','reference','aspect'}


def rows(stream):
    header=None
    for line in stream:
        if not line.strip():continue
        cells=next(csv.reader([line],delimiter='\t'))
        first=cells[0].lstrip('\ufeff')
        if first in ('database_id','#database_id','DatabaseID','#DatabaseID'):
            cells[0]=first;header=[ALIASES.get(c,c) for c in cells]
            if not REQUIRED<=set(header) or len(header)!=len(set(header)):raise ValueError('Unsupported HPOA header')
            break
        if not line.startswith('#'):raise ValueError('Data before a recognized HPOA header')
    if header is None:raise ValueError('HPOA header missing')
    for values in csv.reader((line for line in stream if not line.startswith('#')),delimiter='\t'):
        if not values:continue
        if len(values)!=len(header):raise ValueError('HPOA column count differs from its header')
        yield dict(zip(header,values))
