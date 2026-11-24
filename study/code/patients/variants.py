"""Conservative conversion of explicit causal small variants to VCF genotypes."""

import re

from .models import UnsupportedPatient
from .diagnosis import causal_gene, causal_interpretations


def causal_variants(packet):
    variants = {}
    gene = causal_gene(packet)
    sex = packet.get("subject", {}).get("sex", "UNKNOWN_SEX")

    for genomic in causal_interpretations(packet):
        descriptor = genomic.get("variantInterpretation", {}).get("variationDescriptor", {})
        record = descriptor.get("vcfRecord")

        if not record:
            raise UnsupportedPatient("causal_variant_has_no_vcf_record")

        if record.get("genomeAssembly") not in ("hg38", "GRCh38"):
            raise UnsupportedPatient("unsupported_patient_assembly")

        chrom = chromosome(record.get("chrom", ""))
        position = record.get("pos")
        ref, alt = record.get("ref", ""), record.get("alt", "")

        valid_position = isinstance(position, int) and not isinstance(position, bool) and position > 0
        valid_alleles = re.fullmatch("[ACGT]+", ref) and re.fullmatch("[ACGT]+", alt) and ref != alt

        if not valid_position or not valid_alleles:
            raise UnsupportedPatient("unsupported_causal_allele")

        state = descriptor.get("allelicState", {}).get("id", "")
        genotype = _genotype(state, chrom, position, sex)
        key = (chrom, position, ref, alt)

        if key in variants and variants[key] != genotype:
            raise UnsupportedPatient("conflicting_causal_genotypes")

        variants[key] = genotype

    if not variants:
        raise UnsupportedPatient("no_causal_small_variants")

    loci = [(key[0], key[1]) for key in variants]

    if len(loci) != len(set(loci)):
        raise UnsupportedPatient("multiple_causal_alleles_at_same_position")

    return [{"chrom": key[0], "pos": key[1], "ref": key[2], "alt": key[3], "gt": gt}
            for key, gt in sorted(variants.items(), key=lambda item: order(item[0]))], gene


def chromosome(value):
    value = value.removeprefix("chr")

    if value in ("M", "MT"):
        return "MT"

    if value not in [str(index) for index in range(1, 23)] + ["X", "Y"]:
        raise UnsupportedPatient("unsupported_contig")

    return value


def order(key):
    chrom, position = key[:2]
    ordinal = {"X": 23, "Y": 24, "MT": 25}.get(chrom)

    return (ordinal if ordinal is not None else int(chrom), int(position), *key[2:])


def _genotype(state, chrom, position, sex):
    # GRCh38 pseudoautosomal intervals are inclusive. Ambiguous sex chromosome
    # genotypes require adjudication rather than an invented diploid call.
    par = chrom == "X" and (10001 <= position <= 2781479 or 155701383 <= position <= 156030895)

    if chrom in ("Y", "MT"):
        raise UnsupportedPatient("unsupported_y_or_mitochondrial_genotype")

    if chrom == "X" and sex == "UNKNOWN_SEX":
        raise UnsupportedPatient("sex_required_for_x_genotype")

    match state:
        case "GENO:0000135":
            if chrom == "X" and sex == "MALE" and not par:
                raise UnsupportedPatient("male_x_heterozygous_requires_adjudication")

            return "0/1"

        case "GENO:0000136":
            if chrom == "X" and sex == "MALE" and not par:
                raise UnsupportedPatient("male_x_homozygous_requires_adjudication")

            return "1/1"

        case "GENO:0000134":
            if chrom != "X" or sex != "MALE" or par:
                raise UnsupportedPatient("hemizygous_genotype_requires_adjudication")

            return "1"

        case _:
            raise UnsupportedPatient("unsupported_allelic_state")
