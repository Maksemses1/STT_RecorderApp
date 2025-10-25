import tkinter as tk
from tkinter import simpledialog, messagebox, scrolledtext
import pyaudio
import threading
import queue
import requests
import os
import sys
import wave
import tempfile
from pathlib import Path
import configparser
from pynput import keyboard
import assemblyai as aai
import random

# --- Параметры аудио ---
SAMPLE_RATE = 16000
CHANNELS = 1
FORMAT = pyaudio.paInt16
SAMPLE_SIZE_BYTES = 2
CHUNK = 4096

# --- Задержка для защиты от "дребезга"---
DEBOUNCE_DELAY_SECONDS = 0.3

# --- Настройки сервера бота https://github.com/Maksemses1/TTS-java-discord-bot ---
BOT_SERVER_HOST = "http://109.120.177.49"
BOT_SERVER_PORT = 45678
BOT_SERVER_ENDPOINT = "/transcribe"
BOT_SERVER_URL = f"{BOT_SERVER_HOST}:{BOT_SERVER_PORT}{BOT_SERVER_ENDPOINT}"

ASSEMBLYAI_BASE_URL = "https://api.eu.assemblyai.com"
LANGUAGE = "ru"

# --- Путь к файлу конфигурации ---
CONFIG_FILE = Path.home() / ".assemblyai_nickname_config.ini"
CONFIG_SECTION = "UserSettings"


class VoiceRecorderApp:

    def __init__(self, root, nickname):
        self.root = root
        self.nickname = nickname

        self.api_keys = [
            "d903f9aaba7c4b7ea232dca0bd2971f4", "7086be0ffb064eec91635f156f14f9f1",
            "f246d6400a174e0c9f58740469b8f6c3", "8f6bf27935794ac598a0a607d6125106",
            "6e19cdf296b54a1b8ba6506c61a33a50", "6279d584b21544fda27f7ed994ee3ce3",
            "4435d0da05cb4565ba98299a23e5cd85", "7c7da9d6d20c4f76ad11d8e4daac34b0",
            "e81685fcde2a43afb58e946d5f21566f", "bffcd9feb1d241b587cfff8518f1b62a",
            "d95e891a19de4e28af43a2648ce1b8f8", "41383384947748e6a14aba384d9bad19",
            "f413f5a1542c49339a79a49b04c5cbd3", "56cd8b4b99624f45bf42c94658d02249",
            "581b3ff051804d80b2adb67e01a0162f", "4bf16a7b5fbe474585f786ac6ff43858",
            "9d218b5f73054b48a7a8f04424a456d2", "0291e7695f7841d0b0fc2f5d32ffb120",
            "9c5abdad097f423d9ddbf14c2f34dd11", "0d8d364bc2da4fb4a29c8d3698cf3c34",
            "802bc14db8424c60b99d937f1b77f951", "e183a984a638409c8b889952c66d5a91",
            "6f1207c09fe24223b42213dc140eead5", "fc4385f3cc5e4159a4caf66741415cc3",
            "6173ef61455d411dbb93ebd111a0ea41", "cd67404429a04275a4ebe25bfb6bfbae",
            "167bf46533054c77a8fa501531b61dc5", "b15dbf1b3c9e4873a727450a04ac2974",
            "85c345434ab94ebfae2fea8b96fc486f", "6b13d9c6fb6a457fa790329341ecd017"
        ]

        self.current_key_index = random.randint(0, len(self.api_keys) - 1)
        print(f"Программа запущена. Стартовый индекс ключа: {self.current_key_index}")

        self.key_lock = threading.Lock()

        self.is_recording = False
        self.is_setting_key = False
        self.hotkey = keyboard.Key.space

        self.state_lock = threading.Lock()
        self.start_timer = None
        self.mic_thread = None
        self.stop_event = None
        self.current_audio_frames = None

        self.processing_counter = 0
        self.processing_lock = threading.Lock()

        if not self.setup_assemblyai():
            self.root.destroy()
            return

        self.http_session = requests.Session()

        try:
            self.p_audio = pyaudio.PyAudio()
        except Exception as e:
            messagebox.showerror("Ошибка PyAudio", f"Не удалось инициализировать PyAudio: {e}")
            self.root.destroy()
            return

        self.root.title(f"Диктофон AssemblyAI ({self.nickname})")
        self.setup_ui()

        self.gui_queue = queue.Queue()
        self.root.after(100, self.process_gui_queue)

        self.key_listener = None
        self.start_key_listener()
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

    def get_next_api_key(self):
        with self.key_lock:
            key_to_use = self.api_keys[self.current_key_index]
            current_index_for_log = self.current_key_index
            self.current_key_index = (self.current_key_index + 1) % len(self.api_keys)
            print(f"Используется ключ API #{current_index_for_log + 1} (Индекс: {current_index_for_log})")
            return key_to_use, current_index_for_log + 1

    def setup_assemblyai(self):
        try:
            aai.settings.base_url = ASSEMBLYAI_BASE_URL
            return True
        except Exception as e:
            messagebox.showerror("Ошибка AssemblyAI", f"Не удалось настроить клиент: {e}")
            return False

    def setup_ui(self):
        self.root.geometry("450x350")
        self.record_button = tk.Button(self.root, text="Нажми и говори", font=("Arial", 16, "bold"), height=3)
        self.record_button.pack(fill=tk.X, padx=10, pady=10)
        self.record_button.bind("<ButtonPress-1>", lambda e: self.start_recording())
        self.record_button.bind("<ButtonRelease-1>", lambda e: self.stop_recording_and_send())
        self.result_area = scrolledtext.ScrolledText(self.root, height=10, wrap=tk.WORD, state=tk.DISABLED)
        self.result_area.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)
        bottom_frame = tk.Frame(self.root)
        bottom_frame.pack(fill=tk.X, padx=10, pady=5)
        self.set_key_button = tk.Button(bottom_frame, text="Клавиша: ПРОБЕЛ", command=self.on_set_key_press)
        self.set_key_button.pack(side=tk.LEFT, padx=(0, 5))
        self.settings_button = tk.Button(bottom_frame, text="Конфиг...", command=self.change_settings)
        self.settings_button.pack(side=tk.LEFT, padx=5)
        self.status_label = tk.Label(bottom_frame, text="Нажмите кнопку или удерживайте клавишу", anchor=tk.W)
        self.status_label.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=5)

    def start_key_listener(self):
        def run_listener():
            with keyboard.Listener(on_press=self.on_key_press, on_release=self.on_key_release) as listener:
                self.key_listener = listener
                listener.join()

        listener_thread = threading.Thread(target=run_listener, daemon=True)
        listener_thread.start()

    def process_gui_queue(self):
        try:
            while not self.gui_queue.empty():
                task, args = self.gui_queue.get_nowait()
                task(*args)
        except queue.Empty:
            pass
        finally:
            self.root.after(100, self.process_gui_queue)

    def queue_gui_update(self, task, *args):
        self.gui_queue.put((task, args))

    def update_status_label(self, text):
        self.status_label.config(text=text)

    def update_record_button(self, text, enabled):
        self.record_button.config(text=text, state=tk.NORMAL if enabled else tk.DISABLED)

    def update_set_key_button(self, text, enabled):
        self.set_key_button.config(text=text, state=tk.NORMAL if enabled else tk.DISABLED)

    def update_settings_button(self, enabled):
        self.settings_button.config(state=tk.NORMAL if enabled else tk.DISABLED)

    def update_result_area(self, text):
        self.result_area.config(state=tk.NORMAL)
        self.result_area.delete(1.0, tk.END)
        self.result_area.insert(tk.END, text)
        self.result_area.config(state=tk.DISABLED)

    def get_key_name(self, key):
        try:
            return key.char.upper()
        except AttributeError:
            return key.name.upper()

    def normalize_key(self, key):
        if isinstance(key, keyboard.KeyCode):
            try:
                return keyboard.KeyCode.from_char(key.char.lower())
            except (AttributeError, TypeError):
                return key
        return key

    def on_key_press(self, key):
        if self.is_setting_key:
            self.hotkey = self.normalize_key(key)
            self.is_setting_key = False
            key_name = self.get_key_name(self.hotkey)
            self.queue_gui_update(self.update_set_key_button, f"Клавиша: {key_name}", True)
            self.queue_gui_update(self.update_settings_button, True)
            self.queue_gui_update(self.update_status_label, f"Новая клавиша '{key_name}' установлена.")
            return

        normalized_key = self.normalize_key(key)
        if normalized_key == self.hotkey:
            self.start_recording()

    def on_key_release(self, key):
        normalized_key = self.normalize_key(key)
        if normalized_key == self.hotkey:
            self.stop_recording_and_send()

    def on_set_key_press(self):
        self.is_setting_key = True
        self.update_set_key_button("Нажмите новую клавишу...", False)
        self.update_settings_button(False)
        self.update_status_label("Нажмите любую клавишу для назначения...")



    def start_recording(self):
        with self.state_lock:
            if self.is_recording:
                return


            self.is_recording = True
            self.current_audio_frames = []
            self.stop_event = threading.Event()

            self.start_timer = threading.Timer(
                DEBOUNCE_DELAY_SECONDS,
                self.actually_start_threads
            )
            self.start_timer.start()

        # Обновляем GUI немедленно
        self.queue_gui_update(self.update_record_button, "ИДЕТ ЗАПИСЬ...", False)
        self.queue_gui_update(self.update_set_key_button, self.set_key_button.cget("text"), False)
        self.queue_gui_update(self.update_settings_button, False)
        self.queue_gui_update(self.update_result_area, "")

        with self.processing_lock:
            count = self.processing_counter
        if count > 0:
            self.queue_gui_update(self.update_status_label, f"Запись... (Фоном: {count})")
        else:
            self.queue_gui_update(self.update_status_label, "Запись...")

    def actually_start_threads(self):
        try:
            with self.state_lock:
                if not self.is_recording:
                    return

                frames_list = self.current_audio_frames
                stop_event = self.stop_event

                self.mic_thread = threading.Thread(
                    target=self._record_audio_thread,
                    args=(frames_list, stop_event),
                    daemon=True
                )
                self.mic_thread.start()
                self.start_timer = None

        except Exception as e:
            with self.state_lock:
                self.is_recording = False
                self.start_timer = None
                self.mic_thread = None
                self.stop_event = None
                self.current_audio_frames = None

            self.queue_gui_update(self.update_status_label, f"Ошибка запуска потоков: {e}")
            self.queue_gui_update(self.update_record_button, "Нажми и говори", True)
            self.queue_gui_update(self.update_set_key_button, self.set_key_button.cget("text"), True)
            self.queue_gui_update(self.update_settings_button, True)

    def _record_audio_thread(self, frames_list, stop_event):
        stream = None
        try:
            stream = self.p_audio.open(format=FORMAT,
                                       channels=CHANNELS,
                                       rate=SAMPLE_RATE,
                                       input=True,
                                       frames_per_buffer=CHUNK)

            self.queue_gui_update(self.update_status_label, "Идет запись...")

            while not stop_event.is_set():
                try:
                    data = stream.read(CHUNK)
                    frames_list.append(data)
                except (IOError, OSError):
                    break
        except Exception as e:
            self.queue_gui_update(self.update_status_label, f"Ошибка микрофона: {e}")
            if stop_event:
                stop_event.set()
        finally:
            if stream:
                stream.stop_stream()
                stream.close()

    def stop_recording_and_send(self):
        """
        Останавливает запись и *немедленно* освобождает GUI,
        запуская обработку в фоновом потоке.
        """
        timer_was_cancelled = False
        frames_to_process = None
        thread_to_join = None

        with self.state_lock:
            if not self.is_recording:
                return

            if self.start_timer and self.start_timer.is_alive():
                self.start_timer.cancel()
                self.start_timer = None
                self.is_recording = False
                self.mic_thread = None
                self.stop_event = None
                self.current_audio_frames = None
                timer_was_cancelled = True

            elif self.stop_event:
                self.stop_event.set()

                frames_to_process = self.current_audio_frames
                thread_to_join = self.mic_thread

                self.is_recording = False
                self.mic_thread = None
                self.stop_event = None
                self.current_audio_frames = None

            else:
                self.is_recording = False
                timer_was_cancelled = True
                self.start_timer = None

        if timer_was_cancelled:
            self.queue_gui_update(self.update_record_button, "Нажми и говори", True)
            self.queue_gui_update(self.update_set_key_button, self.set_key_button.cget("text"), True)
            self.queue_gui_update(self.update_settings_button, True)
            self.queue_gui_update(self.update_status_label, "Слишком коротко, отменено.")
        else:
            self.queue_gui_update(self.update_record_button, "Нажми и говори", True)
            self.queue_gui_update(self.update_set_key_button, self.set_key_button.cget("text"), True)
            self.queue_gui_update(self.update_settings_button, True)

            with self.processing_lock:
                self.processing_counter += 1
                count = self.processing_counter

            self.queue_gui_update(self.update_status_label, f"Обработка... (Задач: {count})")

            processing_thread = threading.Thread(
                target=self.finish_recording_and_transcribe,
                args=(frames_to_process, thread_to_join),
                daemon=True
            )
            processing_thread.start()

    def finish_recording_and_transcribe(self, frames, mic_thread):
        temp_wav_path = None
        final_text = ""
        current_key_num_for_status = 0
        try:
            if mic_thread:
                mic_thread.join()

            if not frames:
                self.queue_gui_update(self.update_status_label, "Нет данных для распознавания.")
                raise Exception("No audio frames recorded")
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                temp_wav_path = tf.name
                wf = wave.open(tf, 'wb')
                wf.setnchannels(CHANNELS)
                wf.setsampwidth(SAMPLE_SIZE_BYTES)
                wf.setframerate(SAMPLE_RATE)
                wf.writeframes(b''.join(frames))
                wf.close()

            try:
                current_api_key, current_key_num_for_status = self.get_next_api_key()
                aai.settings.api_key = current_api_key
                self.queue_gui_update(self.update_status_on_recognize_start, current_key_num_for_status)
            except Exception as e:
                raise Exception(f"Ошибка получения ключа: {e}")

            config = aai.TranscriptionConfig(
                language_code="ru",
                punctuate=True,
                format_text=True,
                speech_models=["universal"]
            )
            transcriber = aai.Transcriber(config=config)
            transcript = transcriber.transcribe(temp_wav_path)

            if transcript.status == aai.TranscriptStatus.error:
                error_msg = transcript.error
                if "unauthorized" in error_msg.lower() or "authentication" in error_msg.lower():
                    raise Exception(f"Ошибка Ключа #{current_key_num_for_status}: Не авторизован.")
                raise Exception(f"Ошибка AssemblyAI: {error_msg}")

            final_text = transcript.text.strip() if transcript.text else ""


            self.queue_gui_update(self.append_result_area, final_text)

            if final_text:
                self.send_text_to_bot(final_text)
            else:
                self.queue_gui_update(self.update_status_label, "Распознан пустой текст.")

        except Exception as e:
            error_msg = str(e)
            print(f"Ошибка в finish_recording_and_transcribe: {error_msg}", file=sys.stderr)
            if "No audio frames" not in error_msg:
                self.queue_gui_update(self.update_status_label, f"Ошибка: {error_msg}")

        finally:
            if temp_wav_path and os.path.exists(temp_wav_path):
                try:
                    os.remove(temp_wav_path)
                except Exception as e:
                    print(f"Не удалось удалить временный файл {temp_wav_path}: {e}", file=sys.stderr)

            with self.processing_lock:
                self.processing_counter -= 1
                count = self.processing_counter

            self.queue_gui_update(self.update_status_on_finish, count)


    def append_result_area(self, text_to_append):
        if not text_to_append:
            return
        self.result_area.config(state=tk.NORMAL)
        current_text = self.result_area.get(1.0, tk.END).strip()
        if current_text:
            self.result_area.insert(tk.END, f"\n{text_to_append}")
        else:
            self.result_area.insert(tk.END, text_to_append)
        self.result_area.see(tk.END)  # Прокрутить вниз
        self.result_area.config(state=tk.DISABLED)

    def update_status_on_recognize_start(self, key_num):
        with self.state_lock:
            if self.is_recording:
                self.update_status_label(f"Идет запись... (Распознавание #{key_num}...)")
                return

        self.update_status_label(f"Распознавание (Ключ #{key_num})...")

    def update_status_on_finish(self, remaining_jobs):
        with self.state_lock:
            if self.is_recording:

                if remaining_jobs > 0:
                    self.update_status_label(f"Идет запись... (Фоном: {remaining_jobs})")
                else:
                    self.update_status_label("Идет запись...")
                return

        current_status = self.status_label.cget("text")

        if remaining_jobs > 0:

            if "Ошибка" not in current_status:
                self.update_status_label(f"Обработка... (Осталось: {remaining_jobs})")
        else:

            if "Ошибка" not in current_status and "отправлен" not in current_status:
                key_name = self.get_key_name(self.hotkey)
                self.update_status_label(f"Готово! Удерживайте '{key_name}' для записи.")

    def send_text_to_bot(self, text):
        def send_task():
            message_to_send = f"{self.nickname}: {text}"
            try:
                response = self.http_session.post(
                    BOT_SERVER_URL,
                    data=message_to_send.encode('utf-8'),
                    headers={'Content-Type': 'text/plain; charset=utf-8'},
                    timeout=10
                )
                if 200 <= response.status_code < 300:
                    print("Текст успешно отправлен боту.")
                else:
                    print(f"Ошибка сервера бота: {response.status_code}")

            except requests.exceptions.RequestException as e:
                print(f"Ошибка HTTP-запроса: {e}", file=sys.stderr)
                self.queue_gui_update(self.update_status_label, f"Ошибка CPOSt: {e}")

        threading.Thread(target=send_task, daemon=True).start()

    def on_closing(self):
        with self.state_lock:
            if self.start_timer:
                self.start_timer.cancel()
            if self.stop_event:
                self.stop_event.set()
            self.is_recording = False

        if self.key_listener:
            self.key_listener.stop()
        if self.p_audio:
            self.p_audio.terminate()
        self.root.destroy()
        print("Приложение закрыто.")

    def save_config(self, nickname):
        config = configparser.ConfigParser()
        config[CONFIG_SECTION] = {'nickname': nickname}
        try:
            with open(CONFIG_FILE, 'w', encoding='utf-8') as configfile:
                config.write(configfile)
        except Exception as e:
            print(f"Не удалось сохранить конфиг: {e}", file=sys.stderr)

    def change_settings(self):
        new_nickname = simpledialog.askstring(
            "Настройки", "Введите новый никнейм:",
            initialvalue=self.nickname, parent=self.root
        )
        if new_nickname is None: return
        if not new_nickname.strip():
            messagebox.showerror("Ошибка", "Никнейм не может быть пустым.", parent=self.root)
            return

        self.nickname = new_nickname.strip()
        self.root.title(f"Диктофон AssemblyAI ({self.nickname})")
        messagebox.showinfo("Успех", "Никнейм успешно обновлен.", parent=self.root)
        self.save_config(self.nickname)


def load_config():
    if not CONFIG_FILE.exists(): return None
    config = configparser.ConfigParser()
    try:
        config.read(CONFIG_FILE, encoding='utf-8')
        nickname = config.get(CONFIG_SECTION, 'nickname', fallback=None)
        if nickname: return nickname
        return None
    except Exception as e:
        print(f"Не удалось прочитать конфиг: {e}", file=sys.stderr)
        return None


def get_user_input(temp_root):
    nickname = None
    while not nickname:
        nickname = simpledialog.askstring("Вход", "Введите ваш никнейм:", parent=temp_root)
        if nickname is None: sys.exit(0)
        if not nickname.strip():
            messagebox.showerror("Ошибка", "Никнейм не может быть пустым.", parent=temp_root)
            nickname = None
    return nickname.strip()


def main():
    nickname = load_config()
    temp_root = tk.Tk()
    temp_root.withdraw()

    if not nickname:
        nickname = get_user_input(temp_root)
        temp_app_root = tk.Tk()
        temp_app_root.withdraw()
        temp_app = VoiceRecorderApp(temp_app_root, "")
        temp_app.save_config(nickname)
        temp_app.root.destroy()

    temp_root.destroy()
    main_root = tk.Tk()
    app = VoiceRecorderApp(main_root, nickname)
    if main_root.winfo_exists():
        main_root.mainloop()


if __name__ == "__main__":
    main()