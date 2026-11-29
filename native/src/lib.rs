//! Lectura opcional de metadatos y portadas para Melomaniac.
//!
//! Devuelve los mismos campos que `engine.audio_metadata.read_audio_metadata`
//! y los bytes de la portada incrustada, en una sola apertura del archivo.
//! La normalización y la escritura siguen en Python/Mutagen.

use lofty::file::{AudioFile, TaggedFileExt};
use lofty::tag::{Accessor, ItemKey};
use pyo3::{
    exceptions::PyValueError,
    prelude::*,
    types::{PyBytes, PyDict},
};

const MAX_COVER_BYTES: usize = 20 * 1024 * 1024;

struct TrackData {
    fields: Vec<(&'static str, String)>,
    duration_ms: u64,
    cover: Option<Vec<u8>>,
}

fn read_track_sync(path: &str) -> Result<TrackData, String> {
    let audio = lofty::read_from_path(path).map_err(|err| err.to_string())?;
    let mut fields = Vec::new();
    let mut cover = None;

    if let Some(tag) = audio.primary_tag().or_else(|| audio.first_tag()) {
        for (field, key) in [
            ("title", ItemKey::TrackTitle),
            ("artist", ItemKey::TrackArtist),
            ("album", ItemKey::AlbumTitle),
            ("album_artist", ItemKey::AlbumArtist),
            ("date", ItemKey::RecordingDate),
            ("genre", ItemKey::Genre),
            ("isrc", ItemKey::Isrc),
        ] {
            if let Some(value) = tag.get_string(key) {
                let value = value.trim();
                if !value.is_empty() {
                    fields.push((field, value.to_owned()));
                }
            }
        }

        let track = tag.track().unwrap_or(0);
        if track > 0 {
            let total = tag.track_total().unwrap_or(0);
            fields.push((
                "track_number",
                if total > 0 {
                    format!("{track}/{total}")
                } else {
                    track.to_string()
                },
            ));
        }

        cover = tag
            .pictures()
            .first()
            .filter(|picture| !picture.data().is_empty() && picture.data().len() <= MAX_COVER_BYTES)
            .map(|picture| picture.data().to_vec());
    }

    Ok(TrackData {
        fields,
        duration_ms: audio.properties().duration().as_millis() as u64,
        cover,
    })
}

#[pyfunction]
fn read_track<'py>(
    py: Python<'py>,
    path: String,
) -> PyResult<(Bound<'py, PyDict>, Option<Bound<'py, PyBytes>>)> {
    let data = py
        .detach(|| read_track_sync(&path))
        .map_err(PyValueError::new_err)?;
    let fields = PyDict::new(py);
    for (field, value) in data.fields {
        fields.set_item(field, value)?;
    }
    if data.duration_ms > 0 {
        fields.set_item("duration_ms", data.duration_ms)?;
    }
    Ok((
        fields,
        data.cover.as_deref().map(|bytes| PyBytes::new(py, bytes)),
    ))
}

#[pymodule]
fn melomaniac_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(read_track, module)?)?;
    module.add("__version__", env!("CARGO_PKG_VERSION"))?;
    Ok(())
}
