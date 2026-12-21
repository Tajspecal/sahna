(() => {
    const toggle = document.getElementById("filter-toggle");
    const panel = document.getElementById("filters-panel");
    const categoryFilter = document.getElementById("filter-category");
    const venueFilter = document.getElementById("filter-venue");
    const reset = document.getElementById("filter-reset");
    const count = document.getElementById("filter-count");
    const empty = document.getElementById("filter-empty");
    const cards = Array.from(document.querySelectorAll(".event-card"));

    if (!toggle || !panel || !categoryFilter || !venueFilter || !reset || !count || !empty) return;

    const featuredTrack = document.getElementById("featured-track");
    if (featuredTrack) {
        const featuredSlides = Array.from(featuredTrack.querySelectorAll("[data-feature-slide]"));
        if (featuredSlides.length > 1) {
            let autoplayTimer;
            let resumeTimer;
            let animationFrame = 0;
            const pauseAutoplay = () => {
                window.clearInterval(autoplayTimer);
                window.clearTimeout(resumeTimer);
                window.cancelAnimationFrame(animationFrame);
                animationFrame = 0;
            };
            const animateScrollTo = (target) => {
                const start = featuredTrack.scrollLeft;
                const distance = target - start;
                const startedAt = performance.now();
                const animate = (now) => {
                    const progress = Math.min((now - startedAt) / 800, 1);
                    const eased = progress < 0.5
                        ? 4 * progress ** 3
                        : 1 - Math.pow(-2 * progress + 2, 3) / 2;
                    featuredTrack.scrollLeft = start + distance * eased;
                    if (progress < 1) {
                        animationFrame = window.requestAnimationFrame(animate);
                    } else {
                        animationFrame = 0;
                    }
                };
                animationFrame = window.requestAnimationFrame(animate);
            };
            const startAutoplay = () => {
                pauseAutoplay();
                autoplayTimer = window.setInterval(() => {
                    const gap = parseFloat(getComputedStyle(featuredTrack).columnGap) || 0;
                    const slideStep = featuredSlides[0].getBoundingClientRect().width + gap;
                    const maxScroll = featuredTrack.scrollWidth - featuredTrack.clientWidth;
                    const atEnd = maxScroll - featuredTrack.scrollLeft <= 2;
                    const target = atEnd ? 0 : Math.min(maxScroll, featuredTrack.scrollLeft + slideStep);
                    animateScrollTo(target);
                }, 4000);
            };

            const pagination = document.getElementById("featured-pagination");
            let pagePositions = [];
            let paginationButtons = [];
            const updatePaginationState = () => {
                if (!pagePositions.length) return;
                let activeIndex = 0;
                let nearestDistance = Infinity;
                pagePositions.forEach((position, index) => {
                    const distance = Math.abs(featuredTrack.scrollLeft - position);
                    if (distance < nearestDistance) {
                        nearestDistance = distance;
                        activeIndex = index;
                    }
                });
                paginationButtons.forEach((button, index) => {
                    button.setAttribute("aria-pressed", String(index === activeIndex));
                });
            };
            const updatePaginationLabels = () => {
                paginationButtons.forEach((button, index) => {
                    button.setAttribute(
                        "aria-label",
                        window.SahnaI18n.t("go_to_featured_slide", { number: index + 1 }),
                    );
                });
            };
            const buildPagination = () => {
                if (!pagination) return;
                const gap = parseFloat(getComputedStyle(featuredTrack).columnGap) || 0;
                const slideStep = featuredSlides[0].getBoundingClientRect().width + gap;
                const maxScroll = Math.max(0, featuredTrack.scrollWidth - featuredTrack.clientWidth);
                const maxSlideIndex = Math.max(0, Math.round(maxScroll / slideStep));
                const pageCount = Math.min(7, maxSlideIndex + 1);
                const positions = Array.from({ length: pageCount }, (_, index) => {
                    if (index === pageCount - 1) return maxScroll;
                    const slideIndex = Math.round(index * maxSlideIndex / (pageCount - 1));
                    return Math.min(maxScroll, slideIndex * slideStep);
                });

                pagePositions = positions;
                pagination.replaceChildren();
                paginationButtons = positions.map((position) => {
                    const button = document.createElement("button");
                    button.type = "button";
                    button.className = "featured-dot";
                    button.setAttribute("aria-pressed", "false");
                    button.addEventListener("click", () => {
                        pauseAutoplay();
                        animateScrollTo(position);
                        resumeTimer = window.setTimeout(startAutoplay, 5000);
                    });
                    pagination.append(button);
                    return button;
                });
                updatePaginationLabels();
                updatePaginationState();
            };

            buildPagination();
            featuredTrack.addEventListener("scroll", updatePaginationState, { passive: true });
            window.addEventListener("resize", buildPagination);
            window.addEventListener("sahna-language-change", updatePaginationLabels);
            featuredTrack.addEventListener("pointerdown", pauseAutoplay);
            featuredTrack.addEventListener("pointerup", startAutoplay);
            featuredTrack.addEventListener("pointercancel", startAutoplay);
            featuredTrack.addEventListener("wheel", () => {
                pauseAutoplay();
                resumeTimer = window.setTimeout(startAutoplay, 1200);
            }, { passive: true });
            startAutoplay();
        }
    }

    const calendar = document.getElementById("calendar-days");
    const calendarAll = document.getElementById("calendar-all");
    const calendarMonth = document.getElementById("calendar-month");
    const calendarPrev = document.getElementById("calendar-prev");
    const calendarNext = document.getElementById("calendar-next");
    const calendarPicker = document.getElementById("calendar-picker");

    const monthNames = () => window.SahnaI18n.t("months");
    const weekdayNames = () => window.SahnaI18n.t("weekdays");
    const eventDates = new Set(cards.map((card) => card.dataset.date));
    let selectedDate = null;

    const parseDate = (value) => {
        const [year, month, day] = value.split("-").map(Number);
        return new Date(year, month - 1, day);
    };
    const formatDate = (date) => {
        const year = date.getFullYear();
        const month = String(date.getMonth() + 1).padStart(2, "0");
        const day = String(date.getDate()).padStart(2, "0");
        return `${year}-${month}-${day}`;
    };
    const addDays = (date, days) => {
        const result = new Date(date);
        result.setDate(result.getDate() + days);
        return result;
    };

    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const sortedEventDates = Array.from(eventDates).map(parseDate).sort((a, b) => a - b);
    let windowStart = sortedEventDates.find((date) => date >= today) || sortedEventDates[0] || today;
    windowStart = addDays(windowStart, -windowStart.getDay());

    toggle.addEventListener("click", () => {
        const isExpanded = toggle.getAttribute("aria-expanded") === "true";
        toggle.setAttribute("aria-expanded", String(!isExpanded));
        panel.hidden = isExpanded;
    });

    const applyFilters = () => {
        let visibleCount = 0;
        cards.forEach((card) => {
            const matchesCategory = !categoryFilter.value || card.dataset.category === categoryFilter.value;
            const matchesVenue = !venueFilter.value || card.dataset.venue === venueFilter.value;
            const matchesDate = !selectedDate || card.dataset.date === selectedDate;
            card.hidden = !(matchesCategory && matchesVenue && matchesDate);
            if (!card.hidden) visibleCount += 1;
        });
        count.textContent = String(visibleCount);
        empty.hidden = visibleCount > 0;
    };

    const renderCalendar = () => {
        if (!calendar || !calendarMonth || !calendarPicker) return;

        const months = monthNames();
        const weekdays = weekdayNames();
        Array.from(calendar.querySelectorAll(".calendar-day")).forEach((day) => day.remove());

        const endDate = addDays(windowStart, 13);
        if (windowStart.getMonth() === endDate.getMonth()) {
            const month = months[windowStart.getMonth()];
            calendarMonth.textContent = `${month.charAt(0).toLocaleUpperCase(window.SahnaI18n.locale)}${month.slice(1)} ${windowStart.getFullYear()}`;
        } else {
            const startMonth = months[windowStart.getMonth()];
            const endMonth = months[endDate.getMonth()];
            calendarMonth.textContent =
                `${startMonth.charAt(0).toLocaleUpperCase(window.SahnaI18n.locale)}${startMonth.slice(1)} — ` +
                `${endMonth} ${endDate.getFullYear()}`;
        }

        for (let offset = 0; offset < 14; offset += 1) {
            const date = addDays(windowStart, offset);
            const value = formatDate(date);
            const button = document.createElement("button");
            button.type = "button";
            button.className = "calendar-day";
            button.dataset.date = value;
            button.setAttribute("aria-label", window.SahnaI18n.formatDate(formatDate(date), { dateOnly: true }));
            button.setAttribute("aria-pressed", String(value === selectedDate));
            if (value === formatDate(today)) button.classList.add("is-today");
            if (eventDates.has(value)) button.classList.add("has-events");

            const number = document.createElement("span");
            number.className = "calendar-day__number";
            number.textContent = String(date.getDate());
            const weekday = document.createElement("span");
            weekday.className = "calendar-day__weekday";
            weekday.textContent = weekdays[date.getDay()];
            button.append(number, weekday);

            button.addEventListener("click", () => {
                selectedDate = value;
                calendarAll.setAttribute("aria-pressed", "false");
                if (calendarPicker) calendarPicker.value = value;
                renderCalendar();
                applyFilters();
            });
            calendar.insertBefore(button, null);
        }
    };

    if (calendarAll) {
        calendarAll.addEventListener("click", () => {
            selectedDate = null;
            calendarAll.setAttribute("aria-pressed", "true");
            if (calendarPicker) calendarPicker.value = "";
            renderCalendar();
            applyFilters();
            window.addEventListener("sahna-language-change", renderCalendar);
        });
    }
    if (calendarPrev) {
        calendarPrev.addEventListener("click", () => {
            windowStart = addDays(windowStart, -14);
            renderCalendar();
        });
    }
    if (calendarNext) {
        calendarNext.addEventListener("click", () => {
            windowStart = addDays(windowStart, 14);
            renderCalendar();
        });
    }
    if (calendarPicker) {
        calendarPicker.addEventListener("change", () => {
            if (!calendarPicker.value) return;
            selectedDate = calendarPicker.value;
            const date = parseDate(selectedDate);
            windowStart = addDays(date, -date.getDay());
            calendarAll.setAttribute("aria-pressed", "false");
            renderCalendar();
            applyFilters();
        });
    }

    categoryFilter.addEventListener("change", applyFilters);
    venueFilter.addEventListener("change", applyFilters);
    reset.addEventListener("click", () => {
        categoryFilter.value = "";
        venueFilter.value = "";
        selectedDate = null;
        calendarAll.setAttribute("aria-pressed", "true");
        calendarPicker.value = "";
        renderCalendar();
        applyFilters();
    });

    renderCalendar();
    applyFilters();
})();
