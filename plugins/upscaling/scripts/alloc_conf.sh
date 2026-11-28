# Sourced by start.sh: the PyTorch allocator setting the upscaling service runs with.
#
# expandable_segments:True keeps fragmentation down on CUDA. On ROCm it breaks
# the tiled upscale: with it, the first 400 px tile of a 512x512 image comes back
# clean and every later tile NaN (black or noise in the PNG), and the GPU then
# aborts with HSA_STATUS_ERROR_EXCEPTION. Without it the same run is clean
# (RX 7900 XTX, torch 2.14.1+rocm7.2, RealESRGAN_x4plus fp16, HAT-L_SRx4 bf16).
#
# The backend may already export expandable_segments:True (its image and video
# generators set it in their own process), and the plugin inherits that, so on
# ROCm the setting is turned off explicitly rather than left out.

# upscaling_alloc_conf <rocm: 1|0>  -> prints the PYTORCH_CUDA_ALLOC_CONF to use
upscaling_alloc_conf() {
    if [ "$1" = "1" ]; then
        echo "expandable_segments:False"
    else
        echo "expandable_segments:True"
    fi
}

# 1 when the active Python's torch is a ROCm build, else 0.
upscaling_torch_is_rocm() {
    if python -c "import sys, torch; sys.exit(0 if getattr(torch.version, 'hip', None) else 1)" >/dev/null 2>&1; then
        echo 1
    else
        echo 0
    fi
}
