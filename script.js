document.addEventListener("DOMContentLoaded", () => {
  setupNavigation();
  setupHeroSlideshow();
  setupAnimations();
  setupRequestForm();
  setupPhoneFormatter();
  setupFlashDismiss();
  updateCurrentYear();
});

function setupNavigation() {
  const header = document.querySelector(".site-header");
  const toggle = document.querySelector(".nav__toggle");
  const menu = document.querySelector(".nav__list");

  if (!header || !toggle || !menu) {
    return;
  }

  const handleScroll = () => {
    if (window.scrollY > 20) {
      header.classList.add("is-scrolled");
    } else {
      header.classList.remove("is-scrolled");
    }
  };

  handleScroll();
  window.addEventListener("scroll", handleScroll, { passive: true });

  toggle.addEventListener("click", () => {
    const isOpen = menu.classList.toggle("is-open");
    toggle.setAttribute("aria-expanded", String(isOpen));
  });

  document.addEventListener("click", event => {
    if (!menu.classList.contains("is-open")) return;
    if (event.target === toggle || toggle.contains(event.target)) return;
    if (menu.contains(event.target)) return;
    menu.classList.remove("is-open");
    toggle.setAttribute("aria-expanded", "false");
  });
}

function setupHeroSlideshow() {
  const wrapper = document.querySelector('[data-hero-slideshow]');
  if (!wrapper) return;

  const slides = Array.from(wrapper.querySelectorAll('.hero__slide'));
  if (slides.length <= 1) return;

  let index = 0;
  const rotate = () => {
    slides[index].classList.remove('is-active');
    index = (index + 1) % slides.length;
    slides[index].classList.add('is-active');
  };

  let timer = setInterval(rotate, 6500);

  const handleVisibility = () => {
    if (document.hidden) {
      if (timer) {
        clearInterval(timer);
        timer = null;
      }
    } else if (!timer) {
      timer = setInterval(rotate, 6500);
    }
  };

  document.addEventListener('visibilitychange', handleVisibility);
}

function setupAnimations() {
  const targets = document.querySelectorAll("[data-animate]");
  if (!targets.length) return;

  if (!("IntersectionObserver" in window)) {
    targets.forEach(el => el.classList.add("is-visible"));
    return;
  }

  const observer = new IntersectionObserver(entries => {
    entries.forEach(entry => {
      if (entry.isIntersecting) {
        entry.target.classList.add("is-visible");
        observer.unobserve(entry.target);
      }
    });
  }, {
    rootMargin: "0px",
    threshold: 0.2
  });

  targets.forEach(el => observer.observe(el));
}

function setupRequestForm() {
  const form = document.getElementById("requestForm");
  if (!form) return;

  const endpoint = form.dataset.endpoint;
  if (!endpoint || typeof window.fetch !== "function") {
    return; // graceful fallback to native form submit
  }

  const feedback = form.querySelector(".form__feedback");
  const submitBtn = form.querySelector("button[type='submit']");

  const handleSubmit = async event => {
    event.preventDefault();

    if (feedback) {
      feedback.textContent = "";
      feedback.classList.remove("is-success", "is-error");
    }

    if (!form.reportValidity()) {
      if (feedback) {
        feedback.textContent = "Controleer alsjeblieft je gegevens.";
        feedback.classList.add("is-error");
      }
      return;
    }

    const payload = buildPayload(new FormData(form));

    try {
      setLoading(submitBtn, true);
      const response = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });

      if (!response.ok) {
        const error = await parseError(response);
        throw new Error(error || "Versturen is helaas niet gelukt.");
      }

      const result = await response.json();
      if (result.redirectUrl) {
        window.location.assign(result.redirectUrl);
        return;
      }

      if (feedback) {
        feedback.textContent = "Bedankt! We nemen binnen 48 uur contact met je op.";
        feedback.classList.add("is-success");
      }
      form.reset();
    } catch (error) {
      console.error("Request submission error", error);
      if (feedback) {
        feedback.textContent = error.message || "Er ging iets mis tijdens het versturen.";
        feedback.classList.add("is-error");
      }
    } finally {
      setLoading(submitBtn, false);
    }
  };

  form.addEventListener("submit", handleSubmit);
}

function buildPayload(formData) {
  const name = formData.get("name")?.trim() ?? "";
  const email = formData.get("email")?.trim() ?? "";
  const phone = formData.get("phone")?.trim() ?? "";
  const street = formData.get("street")?.trim() ?? "";
  const city = formData.get("city")?.trim() ?? "";
  const postcode = formData.get("postcode")?.trim() ?? "";
  const service = formData.get("service") ?? "";
  const eventDate = formData.get("eventDate");
  const budget = formData.get("budget");
  const message = formData.get("message")?.trim() ?? "";
  const updates = formData.get("updates") === "on";

  return {
    name,
    email,
    phone,
    street: street || null,
    city: city || null,
    postcode: postcode || null,
    service,
    eventDate: eventDate || null,
    budget: budget || null,
    message,
    wantsUpdates: updates,
    submittedAt: new Date().toISOString(),
    page: window.location.href
  };
}

function setLoading(button, isLoading) {
  if (!button) return;
  if (isLoading) {
    button.dataset.originalText = button.innerHTML;
    button.innerHTML = '<span>Versturen...</span>';
    button.disabled = true;
  } else {
    if (button.dataset.originalText) {
      button.innerHTML = button.dataset.originalText;
      delete button.dataset.originalText;
    }
    button.disabled = false;
  }
}

async function parseError(response) {
  try {
    const data = await response.json();
    if (data?.errors) {
      const firstKey = Object.keys(data.errors)[0];
      return data.errors[firstKey];
    }
    return data?.error || data?.message;
  } catch (error) {
    return null;
  }
}

function setupPhoneFormatter() {
  const field = document.getElementById("phone");
  if (!field) return;

  field.addEventListener("input", () => {
    const digits = field.value.replace(/\D/g, "").slice(0, 11);
    if (!digits) {
      field.value = "";
      return;
    }
    const formatted = digits.replace(/(\d{2})(\d{2})(\d{2})(\d{2})(\d{0,2})/, (_, a, b, c, d, e) => {
      return [a, b, c, d, e].filter(Boolean).join(" ");
    });
    field.value = formatted;
  });
}

function setupFlashDismiss() {
  const flashes = document.querySelectorAll(".flash");
  if (!flashes.length) return;
  setTimeout(() => {
    flashes.forEach(node => {
      node.classList.add("is-hidden");
    });
  }, 5000);
}

function updateCurrentYear() {
  const target = document.getElementById("currentYear");
  if (target) {
    target.textContent = new Date().getFullYear();
  }
}

