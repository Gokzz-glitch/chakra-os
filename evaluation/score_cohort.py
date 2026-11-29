"""Report observed flags and score blinded clip-level adjudications separately."""
import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def wilson95(successes, total):
    if not total:
        return None
    z = 1.959963984540054
    p = successes / total
    z2 = z*z
    radius = z * math.sqrt((p*(1-p) + z2/(4*total))/total)
    center = p + z2/(2*total)
    return [max(0, (center-radius)/(1+z2/total)), min(1, (center+radius)/(1+z2/total))]


def validated_runs(cohort, report):
    clips = {c["patient_id"]: c for c in cohort}
    if not clips or len(clips) != len(cohort) or len({c["sha256"] for c in cohort}) != len(clips):
        raise ValueError("Missing or duplicate original clips")
    seen = set()
    models = set(report["summary"]["by_model"])
    for r in report["runs"]:
        key = r["patient_id"], r["model"]
        c = clips.get(r["patient_id"])
        if (not c or key in seen or r["model"] not in models or r["source_sha256"] != c["sha256"]
                or r["frames"] != c["frames"] or r["skipped"] != 0 or not 0 <= r["flagged_frames"] <= r["frames"]
                or r["threshold"] != .7 or r["comparison"] != "strict_greater_than"):
            raise ValueError("Inconsistent clip/model receipt")
        seen.add(key)
    if seen != {(p,m) for p in clips for m in models}:
        raise ValueError("Incomplete model by original matrix")
    return clips, sorted(models)


def burden(cohort, report):
    clips, models = validated_runs(cohort, report)
    cells = []
    for model in models:
        for label in sorted({c["label"] for c in cohort}):
            runs = [r for r in report["runs"] if r["model"] == model and clips[r["patient_id"]]["label"] == label]
            frames = sum(r["frames"] for r in runs)
            flags = sum(r["flagged_frames"] for r in runs)
            cells.append({"model":model,"source_video_label":label,"clips":len(runs),
                          "flagged_clips":sum(r["flagged_frames"] > 0 for r in runs),
                          "flagged_frames":flags,"frames":frames,"flagged_frame_fraction":ratio(flags,frames)})
    return {"original_clips":len(clips),"original_frames":sum(c["frames"] for c in cohort),
            "frame_model_evaluations":sum(r["frames"] for r in report["runs"]),
            "operator":"strictly greater than", "threshold":.70,"by_model_and_source_label":cells}


REFERENCE_COLUMNS = ["source_sha256","reviewer_1","review_1","reviewer_2","review_2","tie_breaker","tie_break","complete_blinded_review"]


def references(rows, clips):
    result = {}
    valid = {"present","absent","indeterminate"}
    for ref in rows:
        key = ref["source_sha256"]
        a,b = (ref[k].strip() for k in ("review_1","review_2"))
        readers = {ref[k].strip() for k in ("reviewer_1","reviewer_2")}
        if (key in result or key not in clips or ref["complete_blinded_review"] != "yes" or len(readers)!=2
                or "" in readers or a not in valid or b not in valid):
            raise ValueError("Incomplete, duplicate or non-independent adjudication")
        if a != b:
            reviewer = ref["tie_breaker"].strip()
            label = ref["tie_break"].strip()
            if not reviewer or reviewer in readers or label not in valid:
                raise ValueError("Disagreement requires a third blinded review")
        else:
            label = a
        result[key] = label
    if set(result) != set(clips):
        raise ValueError("Reference must account for every prespecified original")
    return result


def score_clips(cohort, report, rows):
    clips, models = validated_runs(cohort,report)
    labels = references(rows, {c["sha256"] for c in clips.values()})
    scores = []
    for model in models:
        counts = Counter()
        for r in report["runs"]:
            if r["model"] != model:
                continue
            truth = labels[r["source_sha256"]]
            if truth == "indeterminate":
                counts["excluded_indeterminate"] += 1
                continue
            positive = r["flagged_frames"] > 0
            counts[{("present",True):"tp", ("absent",True):"fp", ("present",False):"fn", ("absent",False):"tn"}[truth,positive]] += 1
        tp,tn,fp,fn = [counts[k] for k in ("tp","tn","fp","fn")]
        scores.append({"model":model,"tp":tp,"tn":tn,"fp":fp,"fn":fn,"excluded_indeterminate":counts["excluded_indeterminate"],
                       "clip_sensitivity":ratio(tp,tp+fn),"clip_sensitivity_wilson95":wilson95(tp,tp+fn),
                       "clip_specificity":ratio(tn,tn+fp),"clip_specificity_wilson95":wilson95(tn,tn+fp)})
    return {"unit":"original video","decision":"at least one flagged frame","scores":scores}


def main():
    root = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cohort",type=Path,default=root/"cohort.json")
    parser.add_argument("--receipts",type=Path,default=root/"verified-results.json")
    group=parser.add_mutually_exclusive_group()
    group.add_argument("--review-form", type=Path, help="Create an empty blinded CSV without source labels or predictions")
    group.add_argument("--adjudications", type=Path, help="Read completed independent reviews and score clip-level performance")
    args=parser.parse_args()
    cohort,report=read(args.cohort),read(args.receipts)
    if args.review_form:
        validated_runs(cohort, report)
        with args.review_form.open("x",newline="",encoding="utf8") as out:
            writer=csv.DictWriter(out,fieldnames=REFERENCE_COLUMNS)
            writer.writeheader()
            writer.writerows({"source_sha256":key} for key in sorted(c["sha256"] for c in cohort))
        return
    if args.adjudications:
        with args.adjudications.open(encoding="utf-8-sig",newline="") as stream:
            output=score_clips(cohort,report,csv.DictReader(stream))
    else:
        output=burden(cohort,report)
    print(json.dumps(output,indent=2,allow_nan=False))


if __name__ == "__main__":
    main()
