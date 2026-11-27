import os
import cv2
import numpy as np
import torch

# 本地化：不再依赖 ComfyUI 的 folder_paths，权重根目录由环境变量给出
MuseVCheckPointDir = os.environ.get(
    "MUSETALK_ROOT",
    r"D:/Comfy-Desktop/ComfyUI-Installs/ChengGe-ComfyUI/models/diffusers/TMElyralab/MuseTalk",
).replace("\\", "/")

#ffmpeg_path = os.getenv('FFMPEG_PATH')
#if ffmpeg_path is None:
#    print("please download ffmpeg-static and export to FFMPEG_PATH. \nFor example: export FFMPEG_PATH=/musetalk/ffmpeg-4.4-amd64-static")
#elif ffmpeg_path not in os.getenv('PATH'):
#    print("add ffmpeg to path")
#    os.environ["PATH"] = f"{ffmpeg_path}:{os.environ['PATH']}"

    
from musetalk.whisper.audio2feature import Audio2Feature
from musetalk.models.vae import VAE
from musetalk.models.unet import UNet,PositionalEncoding

def load_all_model(version="v15"):
    """version: v15 用 unet.pth(3.2G, 更快) / v1 用 pytorch_model.bin(7.9G)"""
    audio_processor = Audio2Feature(model_path=f"{MuseVCheckPointDir}/whisper/tiny.pt")
    vae = VAE(model_path = f"{MuseVCheckPointDir}/sd-vae-ft-mse/")
    if version == "v15":
        unet = UNet(unet_config=f"{MuseVCheckPointDir}/musetalkV15/musetalk.json",
                    model_path =f"{MuseVCheckPointDir}/musetalkV15/unet.pth",
                    use_float16=True)
    else:
        unet = UNet(unet_config=f"{MuseVCheckPointDir}/musetalk/musetalk.json",
                    model_path =f"{MuseVCheckPointDir}/musetalk/pytorch_model.bin")
    pe = PositionalEncoding(d_model=384)
    return audio_processor,vae,unet,pe

def get_file_type(video_path):
    _, ext = os.path.splitext(video_path)

    if ext.lower() in ['.jpg', '.jpeg', '.png', '.bmp', '.tif', '.tiff']:
        return 'image'
    elif ext.lower() in ['.avi', '.mp4', '.mov', '.flv', '.mkv']:
        return 'video'
    else:
        return 'unsupported'

def get_video_fps(video_path):
    video = cv2.VideoCapture(video_path)
    fps = video.get(cv2.CAP_PROP_FPS)
    video.release()
    return fps

def datagen(whisper_chunks,vae_encode_latents,batch_size=8,delay_frame = 0):
    whisper_batch, latent_batch = [], []
    for i, w in enumerate(whisper_chunks):
        idx = (i+delay_frame)%len(vae_encode_latents)
        latent = vae_encode_latents[idx]
        whisper_batch.append(w)
        latent_batch.append(latent)

        if len(latent_batch) >= batch_size:
            whisper_batch = np.asarray(whisper_batch)
            latent_batch = torch.cat(latent_batch, dim=0)
            yield whisper_batch, latent_batch
            whisper_batch, latent_batch = [], []

    # the last batch may smaller than batch size
    if len(latent_batch) > 0:
        whisper_batch = np.asarray(whisper_batch)
        latent_batch = torch.cat(latent_batch, dim=0)

        yield whisper_batch, latent_batch