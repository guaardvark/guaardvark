import psutil
import logging

try:
    import torch
except ImportError:  # Guaardvark Chat installs without PyTorch
    torch = None

logger = logging.getLogger(__name__)

class HardwareService:
    @staticmethod
    def get_system_capabilities():
        """
        Detects system hardware capabilities (GPU, RAM) and recommends training parameters.
        """
        caps = {
            "device_type": "cpu",
            "gpu_name": None,
            "vram_total_mb": 0,
            "ram_total_mb": 0,
            "recommended_config": {
                "batch_size": 1,
                "gradient_accumulation_steps": 4,
                "max_seq_length": 512,
                "use_4bit": False,
                "lora_rank": 8
            }
        }

        # 1. System RAM
        try:
            mem = psutil.virtual_memory()
            caps["ram_total_mb"] = int(mem.total / (1024 * 1024))
        except Exception as e:
            logger.warning(f"Failed to detect system RAM: {e}")

        # 2. GPU Detection via PyTorch
        if torch is not None and torch.cuda.is_available():
            try:
                caps["device_type"] = "gpu"
                caps["gpu_name"] = torch.cuda.get_device_name(0)
                # Convert bytes to MB
                caps["vram_total_mb"] = int(torch.cuda.get_device_properties(0).total_memory / (1024 * 1024))
                
                # --- Intelligent Recommendations based on VRAM ---
                vram = caps["vram_total_mb"]
                
                # Default Config for GPU
                config = caps["recommended_config"]
                config["use_4bit"] = True # Assume 4-bit is desired for efficiency on consumer cards
                config["lora_rank"] = 16

                if vram >= 22000: # 24GB+ (3090/4090)
                    config.update({
                        "batch_size": 4,
                        "gradient_accumulation_steps": 2,
                        "max_seq_length": 4096
                    })
                elif vram >= 15000: # 16GB (4080/4070 Ti)
                    config.update({
                        "batch_size": 2,
                        "gradient_accumulation_steps": 4,
                        "max_seq_length": 2048
                    })
                elif vram >= 11000: # 12GB (3060/4070)
                    config.update({
                        "batch_size": 1,
                        "gradient_accumulation_steps": 4,
                        "max_seq_length": 2048
                    })
                elif vram >= 7000: # 8GB
                    config.update({
                        "batch_size": 1,
                        "gradient_accumulation_steps": 8,
                        "max_seq_length": 1024
                    })
                else: # < 8GB
                    config.update({
                        "batch_size": 1,
                        "gradient_accumulation_steps": 8,
                        "max_seq_length": 512
                    })
                    
            except Exception as e:
                logger.error(f"Error detecting GPU properties: {e}")
        elif torch is not None and getattr(torch.backends, 'mps', None) and torch.backends.mps.is_available():
            caps["device_type"] = "mps"
            caps["gpu_name"] = "Apple Metal (MPS)"
            caps["vram_total_mb"] = None  # MPS VRAM not directly queryable like CUDA
            config = caps["recommended_config"]
            config.update({"use_4bit": False, "lora_rank": 8, "batch_size": 1})
        elif torch is not None and getattr(torch.version, 'hip', None):
            caps["device_type"] = "rocm"
            caps["gpu_name"] = "AMD ROCm (HIP)"
            try:
                caps["vram_total_mb"] = int(torch.cuda.get_device_properties(0).total_memory / (1024 * 1024)) if torch.cuda.is_available() else None
            except:
                caps["vram_total_mb"] = None
            config = caps["recommended_config"]
            config.update({"use_4bit": True, "lora_rank": 16, "batch_size": 2})
        else:
            caps["device_type"] = "cpu"
            caps["gpu_name"] = "CPU-only"
            caps["vram_total_mb"] = None
            config = caps["recommended_config"]
            config.update({"use_4bit": False, "lora_rank": 8, "batch_size": 1, "max_seq_length": 2048})
            logger.info("Hardware: CPU-only / no accelerator detected")
        
        return caps
