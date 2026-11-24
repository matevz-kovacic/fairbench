"""Compact index of existing snapshot results; no new experiment or interval."""
import json,math
from pathlib import Path
import pandas as pd
P=Path(__file__).resolve().parent


def main():
    plan=json.loads((P/'all-snapshots/plan.json').read_text())['systems'];rows=[]
    for system,directory in [('lirical','lirical'),('exomiser','exomiser-analysis')]:
        for spec in plan[system]['snapshots']:
            source=P/'all-snapshots'/directory/spec['dataset_id']/'cases.csv'
            if not source.exists():continue
            frame=pd.read_csv(source,keep_default_na=False,float_precision='round_trip')
            for cohort,part in [('observed_at_release',frame),('observed_at_every_release',frame[frame.common_cohort])]:
                n=len(part);before=math.fsum(part.baseline_top1);after=math.fsum(part.final_top1)
                traceable=system=='lirical' or bool(part.source_version_traceable.all())
                if traceable:
                    if system=='lirical':
                        exclusive=part.exclusive_source_assertions.gt(0);any_source=part.any_source_assertions.gt(0)
                    else:
                        exclusive=part.exclusive_source_pairs.gt(0)
                        any_source=(part.exclusive_source_pairs+part.mixed_source_pairs).gt(0)
                    own_final=math.fsum(part.loc[any_source,'final_top1'])
                    own_delta=math.fsum(part.loc[any_source,'final_top1']-part.loc[any_source,'baseline_top1'])
                rows.append(dict(system=system,dataset_id=spec['dataset_id'],cohort=cohort,patients=n,
                    baseline_pct=100*before/n,final_pct=100*after/n,temporal_increase_pp=100*(after-before)/n,
                    annotation_source_traceable=traceable,
                    patients_with_exclusive_support=int(exclusive.sum()) if traceable else None,
                    patients_with_any_recorded_own_support=int(any_source.sum()) if traceable else None,
                    own_source_group_endpoint_contribution_pp=100*own_final/n if traceable else None,
                    own_source_group_temporal_contribution_pp=100*own_delta/n if traceable else None,
                    own_source_group_final_credit_share_pct=100*own_final/after if traceable and after else None))
    pd.DataFrame(rows).to_csv(P/'snapshot-overview.csv',index=False)
    return pd.DataFrame(rows)


if __name__=='__main__':
    print(main().to_string(index=False))
