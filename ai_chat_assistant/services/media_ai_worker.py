import argparse
import os
import sys
import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--prompt', required=True)
    parser.add_argument('--model-dir', required=True)
    parser.add_argument('--steps', type=int, default=4)
    parser.add_argument('--strength', type=float, default=0.65)
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--max-dim', type=int, default=384)
    parser.add_argument('--dtype', default='float32', choices=['float32', 'bfloat16', 'float16'])
    parser.add_argument('--guidance', type=float, default=0.0)
    args = parser.parse_args()

    os.environ.setdefault('HF_HUB_DISABLE_SYMLINKS_WARNING', '1')
    os.environ.setdefault('TOKENIZERS_PARALLELISM', 'false')
    os.environ.setdefault('USE_HUB_KERNELS', '0')

    started = time.time()
    import torch
    from PIL import Image

    torch.set_num_threads(max(1, min(12, os.cpu_count() or 4)))
    image = Image.open(args.input).convert('RGB')
    max_dim = max(256, int(args.max_dim))
    scale = min(1.0, float(max_dim) / float(max(image.size)))
    width = max(64, int(round(image.width * scale / 8.0)) * 8)
    height = max(64, int(round(image.height * scale / 8.0)) * 8)
    if (width, height) != image.size:
        image = image.resize((width, height), Image.LANCZOS)

    from diffusers import AutoPipelineForImage2Image

    dtype = {
        'float32': torch.float32,
        'bfloat16': torch.bfloat16,
        'float16': torch.float16,
    }[args.dtype]
    model_dir = args.model_dir
    fp16_unet = os.path.join(model_dir, 'unet', 'diffusion_pytorch_model.fp16.safetensors')
    load_kwargs = {
        'dtype': dtype,
        'use_safetensors': os.path.exists(fp16_unet),
        'local_files_only': True,
    }
    if os.path.exists(fp16_unet):
        load_kwargs['variant'] = 'fp16'
    pipe = AutoPipelineForImage2Image.from_pretrained(model_dir, **load_kwargs)
    pipe.set_progress_bar_config(disable=True)
    try:
        pipe.enable_attention_slicing()
    except Exception:
        pass
    try:
        pipe.enable_vae_slicing()
    except Exception:
        pass

    generator = None
    if args.seed is not None and args.seed >= 0:
        generator = torch.Generator(device='cpu').manual_seed(int(args.seed))

    steps = max(2, min(20, int(args.steps)))
    strength = max(0.15, min(1.0, float(args.strength)))
    with torch.inference_mode():
        result = pipe(
            prompt=args.prompt,
            image=image,
            strength=strength,
            num_inference_steps=steps,
            guidance_scale=float(args.guidance),
            generator=generator,
        )
    out = result.images[0]
    out.save(args.output, format='PNG')
    sys.stderr.write('AI_WORKER_OK elapsed=%.1fs size=%sx%s\n' % (time.time() - started, out.width, out.height))


if __name__ == '__main__':
    main()
