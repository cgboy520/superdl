"""Exhaustive model normalisation: five source formats → canonical; matching semantics."""

from app.core.gpu_models import (
    MIG_PROFILES,
    canonical_gpu_model,
    mig_family,
    mig_profile,
    mig_profiles,
    model_matches,
    qualify_gpu_model,
    supports_mig,
    supports_passthrough,
)


class TestCanonical:
    def test_sku_manual_and_fake(self):
        assert canonical_gpu_model("RTX4090") == "RTX4090"
        assert canonical_gpu_model("H100") == "H100"
        assert canonical_gpu_model("A100") == "A100"

    def test_nvidia_smi(self):
        assert canonical_gpu_model("NVIDIA GeForce RTX 4090") == "RTX4090"
        assert canonical_gpu_model("NVIDIA GeForce RTX 4090 D") == "RTX4090D"
        assert canonical_gpu_model("NVIDIA A100-SXM4-80GB") == "A100-80G"
        assert canonical_gpu_model("NVIDIA H100 80GB HBM3") == "H100-80G"
        assert canonical_gpu_model("NVIDIA H100 PCIe") == "H100"
        assert canonical_gpu_model("Tesla T4") == "T4"
        assert canonical_gpu_model("NVIDIA L40S") == "L40S"
        assert canonical_gpu_model("NVIDIA H20") == "H20"
        assert canonical_gpu_model("NVIDIA GB10") == "GB10"

    def test_lspci_tail(self):
        assert (
            canonical_gpu_model("NVIDIA Corporation AD102 [GeForce RTX 4090] (rev a1)") == "RTX4090"
        )
        assert (
            canonical_gpu_model("NVIDIA Corporation GA100 [A100 SXM4 80GB] (rev a1)") == "A100-80G"
        )

    def test_nvswitch_is_not_a_card(self):
        """An HGX board lists its NVSwitch bridges as NVIDIA devices named after the GPU family."""
        assert canonical_gpu_model("NVIDIA Corporation GA100 [A100 NVSwitch] (rev a1)") is None
        assert canonical_gpu_model("A100 NVSwitch") is None

    def test_cmp_mining_series(self):
        """CMP series: the nvidia-smi generic name cannot be normalised, the model comes from the
        lspci bracket name or a manual SKU."""
        assert canonical_gpu_model("NVIDIA Graphics Device") is None
        assert canonical_gpu_model("NVIDIA Corporation GA100 [CMP 170HX] (rev a1)") == "CMP170HX"
        assert canonical_gpu_model("CMP 170HX") == "CMP170HX"
        assert canonical_gpu_model("CMP170HX") == "CMP170HX"
        assert canonical_gpu_model("CMP-90HX") == "CMP90HX"

    def test_gfd_label(self):
        assert canonical_gpu_model("NVIDIA-GeForce-RTX-4090") == "RTX4090"
        assert canonical_gpu_model("NVIDIA-A100-SXM4-80GB") == "A100-80G"
        assert canonical_gpu_model("NVIDIA-GB10") == "GB10"
        assert canonical_gpu_model("Tesla-V100-SXM2-32GB") == "V100-32G"

    def test_unknown_returns_none(self):
        assert canonical_gpu_model("Moore Threads MTT S4000") is None
        assert canonical_gpu_model("") is None
        assert canonical_gpu_model(None) is None


class TestMatch:
    def test_exact_and_prefix(self):
        assert model_matches("RTX4090", "RTX4090")
        assert model_matches("A100", "A100-80G")
        assert not model_matches("A100-80G", "A100")
        assert not model_matches("RTX4090", "RTX4090D")
        assert not model_matches(None, "RTX4090")
        assert not model_matches("RTX4090", None)


class TestMigTable:
    """A model is cut by MIG exactly when it has a row in the profile table."""

    def test_models_with_and_without_a_table(self):
        for model in ("A30", "A100-40G", "A100-80G", "H100-80G", "H100-94G", "H200-141G", "B200"):
            assert supports_mig(model), model
        for model in ("A100", "H100", "V100-32G", "RTX4090", "GA100-64G", "H20", "A800", None):
            assert not supports_mig(model), model

    def test_bare_family_needs_its_size(self):
        assert mig_family("A100") and mig_family("H100") and mig_family("H200")
        assert not mig_family("A100-80G") and not mig_family("RTX4090") and not mig_family(None)
        assert qualify_gpu_model("A100", 80) == "A100-80G"
        assert qualify_gpu_model("A100-80G", 80) == "A100-80G"
        assert qualify_gpu_model("RTX4090", 24) == "RTX4090"
        assert qualify_gpu_model(None, 80) is None

    def test_every_layout_fits_the_card(self):
        """Slices × per-slice VRAM stays within the card (profile names round the size up by
        under 1 GB), and the compute shares of a card add up to at most the whole card."""
        capacity = {"A30": 24, "B200": 180, "GB200": 186}
        for model, profiles in MIG_PROFILES.items():
            card_gb = capacity.get(model) or int(model.rsplit("-", 1)[1].removesuffix("G"))
            assert len({p.name for p in profiles}) == len(profiles)
            for p in profiles:
                assert p.slices_per_gpu >= 2, (model, p.name)
                assert p.slices_per_gpu * (p.vram_gb - 1) < card_gb, (model, p.name)
                assert 0 < p.compute_pct * p.slices_per_gpu <= 101, (model, p.name)

    def test_profile_lookup(self):
        found = mig_profile("A100-80G", "1g.10gb")
        assert found is not None
        assert (found.slices_per_gpu, found.vram_gb, found.compute_pct) == (7, 10, 14)
        assert mig_profile("A100-80G", "1g.5gb") is None
        assert mig_profile("A100-40G", "1g.5gb") is not None
        assert mig_profile("RTX4090", "1g.10gb") is None and mig_profile(None, None) is None
        assert mig_profiles("GA100-64G") == ()


class TestGa100:
    def test_ga100_is_its_own_family(self):
        """GA100 is not an A100: no whole-card passthrough and no MIG, so it only shares."""
        model = canonical_gpu_model("GA100-PCIE-64GB")
        assert model == "GA100-64G"
        assert not supports_passthrough(model) and not supports_mig(model)
        assert canonical_gpu_model("NVIDIA A100-SXM4-80GB") == "A100-80G"
