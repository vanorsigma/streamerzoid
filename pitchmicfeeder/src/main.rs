use std::{
    convert::Infallible,
    env,
    error::Error,
    process,
    sync::OnceLock,
    thread,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

use axum::{
    Router, body::Body, extract::State, http::header, response::IntoResponse, routing::get,
};
use cpal::{
    ErrorKind, FromSample, I24, Sample, SampleFormat, SizedSample, Stream, StreamConfig, U24,
    traits::{DeviceTrait, HostTrait, StreamTrait},
};
use futures_util::SinkExt;
use pitch_detection::detector::{PitchDetector, autocorrelation::AutocorrelationDetector};
use rtrb::{Consumer, Producer, RingBuffer};
use serde_json::json;
use tokio::sync::{
    broadcast,
    mpsc::{self, Receiver, Sender},
};
use tokio_stream::{StreamExt, wrappers::BroadcastStream};
use tokio_tungstenite::{
    connect_async,
    tungstenite::{self, Message},
};

const MAX_WINDOW: usize = 8192;
const RING_CAPACITY: usize = MAX_WINDOW * 8;
const POWER_THRESHOLD: f32 = 2.44e-4;
const CLARITY_THRESHOLD: f32 = 0.5;
const MIN_VOCAL_HZ: f32 = 60.0;
const MAX_VOCAL_HZ: f32 = 1200.0;
const SMOOTH_TAU: f32 = 0.2;
const BUS_URL: &str = "ws://localhost:3001/senders";
const LOG_PREFIX: &str = "[PitchMicFeeder]";
const LOG_CAPACITY: usize = 1000;

type BoxError = Box<dyn Error + Send + Sync>;
type PitchSender = broadcast::Sender<f32>;

static LOG_TX: OnceLock<Sender<String>> = OnceLock::new();

fn log_line(level: &str, msg: impl AsRef<str>) -> String {
    let line = format!("{LOG_PREFIX} {}", msg.as_ref());
    if level == "error" {
        eprintln!("{line}");
    } else {
        println!("{line}");
    }
    log_entry(level, &line)
}

fn log(level: &str, msg: impl AsRef<str>) {
    if let Some(tx) = LOG_TX.get() {
        let _ = tx.try_send(log_line(level, msg));
    } else {
        log_line(level, msg);
    }
}

fn log_fatal(msg: impl AsRef<str>) -> ! {
    let entry = log_line("error", msg);
    if let Ok((mut ws, _)) = tungstenite::connect(BUS_URL) {
        let _ = ws.send(Message::Text(entry.into()));
    }
    process::exit(1);
}

fn log_entry(level: &str, line: &str) -> String {
    json!({
        "type": "log",
        "level": level,
        "ts": SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_or(0, |d| d.as_millis() as u64),
        "msg": line,
    })
    .to_string()
}

async fn send_logs(url: String, mut log_rx: Receiver<String>) {
    loop {
        if let Ok((mut ws, _)) = connect_async(&url).await {
            while let Some(entry) = log_rx.recv().await {
                if ws.send(Message::Text(entry.into())).await.is_err() {
                    break;
                }
            }
        }
        tokio::time::sleep(Duration::from_secs(2)).await;
    }
}

#[tokio::main]
async fn main() -> Result<(), BoxError> {
    let (log_tx, log_rx) = mpsc::channel(LOG_CAPACITY);
    let _ = LOG_TX.set(log_tx);
    tokio::spawn(send_logs(BUS_URL.to_string(), log_rx));

    let (producer, consumer) = RingBuffer::new(RING_CAPACITY);
    let (sample_rate, _stream) = start_microphone(producer)?;

    let pitch_tx = broadcast::Sender::new(64);
    let feed_tx = pitch_tx.clone();
    thread::spawn(move || feed_pitch(consumer, sample_rate, feed_tx));

    let port = env::var("PITCHMICFEEDER_PORT").unwrap_or_else(|_| "3000".to_string());
    let app = Router::new()
        .route("/pitch", get(pitch_stream))
        .with_state(pitch_tx);
    let listener = tokio::net::TcpListener::bind(format!("127.0.0.1:{port}")).await?;
    log(
        "info",
        format!("Listening on http://{}/pitch", listener.local_addr()?),
    );
    axum::serve(listener, app).await?;

    Ok(())
}

fn start_microphone(producer: Producer<f32>) -> Result<(usize, Stream), BoxError> {
    let device = cpal::default_host()
        .default_input_device()
        .ok_or("no default microphone")?;
    let supported = device.default_input_config()?;
    let config = supported.config();
    let sample_rate = config.sample_rate as usize;

    let stream = match supported.sample_format() {
        SampleFormat::F32 => build_stream::<f32>(&device, config, producer)?,
        SampleFormat::F64 => build_stream::<f64>(&device, config, producer)?,
        SampleFormat::I8 => build_stream::<i8>(&device, config, producer)?,
        SampleFormat::I16 => build_stream::<i16>(&device, config, producer)?,
        SampleFormat::I24 => build_stream::<I24>(&device, config, producer)?,
        SampleFormat::I32 => build_stream::<i32>(&device, config, producer)?,
        SampleFormat::I64 => build_stream::<i64>(&device, config, producer)?,
        SampleFormat::U8 => build_stream::<u8>(&device, config, producer)?,
        SampleFormat::U16 => build_stream::<u16>(&device, config, producer)?,
        SampleFormat::U24 => build_stream::<U24>(&device, config, producer)?,
        SampleFormat::U32 => build_stream::<u32>(&device, config, producer)?,
        SampleFormat::U64 => build_stream::<u64>(&device, config, producer)?,
        format => return Err(format!("unsupported sample format: {format:?}").into()),
    };

    stream.play()?;

    Ok((sample_rate, stream))
}

fn build_stream<T>(
    device: &cpal::Device,
    config: StreamConfig,
    mut producer: Producer<f32>,
) -> Result<Stream, BoxError>
where
    T: SizedSample + Send + 'static,
    f32: FromSample<T>,
{
    let channels = config.channels as usize;

    Ok(device.build_input_stream(
        config,
        move |data: &[T], _: &cpal::InputCallbackInfo| {
            for frame in data.chunks(channels) {
                let _ = producer.push(f32::from_sample(frame[0]));
            }
        },
        |err| match err.kind() {
            ErrorKind::DeviceNotAvailable
            | ErrorKind::HostUnavailable
            | ErrorKind::PermissionDenied
            | ErrorKind::StreamInvalidated
            | ErrorKind::UnsupportedConfig
            | ErrorKind::UnsupportedOperation => {
                log_fatal(format!("Microphone lost: {err}"));
            }
            _ => log("error", format!("Microphone error: {err}")),
        },
        None,
    )?)
}

fn in_vocal_range(hz: f32) -> bool {
    (MIN_VOCAL_HZ..=MAX_VOCAL_HZ).contains(&hz)
}

fn smooth(prev_ln: Option<f32>, hz: f32, dt: f32) -> f32 {
    let ln_hz = hz.ln();
    let alpha = 1.0 - (-dt / SMOOTH_TAU).exp();
    prev_ln.map_or(ln_hz, |prev| prev + alpha * (ln_hz - prev))
}

fn feed_pitch(mut consumer: Consumer<f32>, sample_rate: usize, pitch_tx: PitchSender) {
    let window = (sample_rate / 20)
        .next_power_of_two()
        .clamp(1024, MAX_WINDOW);
    let mut detector = AutocorrelationDetector::<f32>::new(window, window / 2);
    let mut buffer = Vec::with_capacity(RING_CAPACITY + window);
    let mut centered = vec![0.0; window];
    let mut smoothed_ln = None;
    let mut last_emit = Instant::now();

    loop {
        thread::sleep(Duration::from_millis(20));

        while let Ok(chunk) = consumer.read_chunk(window) {
            let (head, tail) = chunk.as_slices();
            buffer.extend_from_slice(head);
            buffer.extend_from_slice(tail);
            chunk.commit_all();
        }

        if buffer.len() < window {
            continue;
        }

        let newest = &buffer[buffer.len() - window..];
        let mean = newest.iter().sum::<f32>() / window as f32;
        for (sample, value) in centered.iter_mut().zip(newest) {
            *sample = value - mean;
        }

        if let Some(pitch) = detector
            .get_pitch(
                &centered,
                sample_rate,
                POWER_THRESHOLD * window as f32,
                CLARITY_THRESHOLD,
            )
            .filter(|pitch| in_vocal_range(pitch.frequency))
        {
            let now = Instant::now();
            let dt = now.duration_since(last_emit).as_secs_f32();
            let smoothed = smooth(smoothed_ln, pitch.frequency, dt);
            smoothed_ln = Some(smoothed);
            last_emit = now;
            let _ = pitch_tx.send(smoothed.exp());
        }

        buffer.clear();
    }
}

async fn pitch_stream(State(pitch_tx): State<PitchSender>) -> impl IntoResponse {
    let stream = BroadcastStream::new(pitch_tx.subscribe())
        .filter_map(Result::ok)
        .map(|hz| Ok::<_, Infallible>(format!("{hz:.2}\n")));

    (
        [(header::CONTENT_TYPE, "application/x-ndjson")],
        Body::from_stream(stream),
    )
}
