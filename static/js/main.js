document.addEventListener("DOMContentLoaded", () => {
    const images = document.querySelectorAll("img[data-cover-id]");

    async function loadArtwork(img) {
        const albumId = img.dataset.coverId;
        let refreshed = false;
        let placeholderShown = false;

        function showPlaceholder() {
            if (placeholderShown) return;
            placeholderShown = true;
            img.removeAttribute("src");
            img.classList.add("cover-placeholder");
            img.alt = "Artwork unavailable — no front cover was found in Cover Art Archive";
        }

        async function fetchArtwork(forceRefresh = false) {
            try {
                const url = `/api/cover/${albumId}${forceRefresh ? "?refresh=1" : ""}`;
                const response = await fetch(url, { cache: "no-store" });
                if (!response.ok) throw new Error(`Artwork endpoint returned ${response.status}`);
                const data = await response.json();

                if (!data.cover_url) {
                    showPlaceholder();
                    return;
                }

                img.src = data.cover_url;
            } catch (error) {
                console.error(`Could not retrieve artwork for album ${albumId}:`, error);
                showPlaceholder();
            }
        }

        img.addEventListener("error", () => {
            if (!refreshed) {
                refreshed = true;
                fetchArtwork(true);
            } else {
                showPlaceholder();
            }
        });

        await fetchArtwork();
    }

    // Only look up artwork as cards approach the viewport. This avoids sending
    // dozens of MusicBrainz searches when a genre page first opens.
    if ("IntersectionObserver" in window) {
        const observer = new IntersectionObserver((entries, currentObserver) => {
            entries.forEach((entry) => {
                if (entry.isIntersecting) {
                    currentObserver.unobserve(entry.target);
                    loadArtwork(entry.target);
                }
            });
        }, { rootMargin: "250px" });

        images.forEach((img) => observer.observe(img));
    } else {
        images.forEach(loadArtwork);
    }
});
