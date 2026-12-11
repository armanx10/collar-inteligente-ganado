(() => {
    "use strict";

    const isDemo =
        document.querySelector(
            'meta[name="workspace-mode"]'
        )?.content === "demo";

    const workspaceUrl = path =>
        isDemo ? "/demo" + path : path;

    window.GanadoApp = Object.freeze({
        isDemo,
        url: workspaceUrl
    });

    const originalFetch = window.fetch.bind(window);

    window.fetch = async (input, init = {}) => {
        const url = new URL(
            input instanceof Request ? input.url : input,
            location.href
        );

        const regularApi =
            url.pathname.startsWith("/api/");

        const demoApi =
            url.pathname.startsWith("/demo/api/");

        if (
            url.origin !== location.origin ||
            !(regularApi || demoApi)
        ) {
            return originalFetch(input, init);
        }

        const method = (
            init.method ||
            (input instanceof Request ? input.method : "GET")
        ).toUpperCase();

        const unsafe = ![
            "GET",
            "HEAD",
            "OPTIONS"
        ].includes(method);

        if (unsafe && isDemo) {
            return new Response(
                JSON.stringify({
                    error:
                        "La demo es de solo lectura. " +
                        "Crea una cuenta para guardar tus registros."
                }),
                {
                    status: 403,
                    headers: {
                        "Content-Type": "application/json"
                    }
                }
            );
        }

        const headers = new Headers(
            init.headers ||
            (input instanceof Request ? input.headers : {})
        );

        if (unsafe) {
            headers.set(
                "X-CSRFToken",
                document.querySelector(
                    'meta[name="csrf-token"]'
                ).content
            );
        }

        let target = input;

        if (isDemo && regularApi) {
            url.pathname = "/demo" + url.pathname;

            target = input instanceof Request
                ? new Request(url, input)
                : url.href;
        }

        const response = await originalFetch(
            target,
            {
                ...init,
                headers
            }
        );

        if (response.status === 401) {
            location.assign(
                "/login?next=" +
                encodeURIComponent(location.pathname)
            );
        }

        return response;
    };

    document.addEventListener(
        "DOMContentLoaded",
        () => {
            document.querySelectorAll(
                "[data-toggle-password]"
            ).forEach(button => {
                button.addEventListener(
                    "click",
                    () => {
                        const input =
                            document.getElementById(
                                button.dataset.togglePassword
                            );

                        const showing =
                            input.type === "password";

                        input.type =
                            showing ? "text" : "password";

                        button.textContent =
                            showing ? "Ocultar" : "Mostrar";

                        button.setAttribute(
                            "aria-pressed",
                            String(showing)
                        );
                    }
                );
            });

            document.querySelector(
                "[data-copy-token]"
            )?.addEventListener(
                "click",
                async () => {
                    const input =
                        document.getElementById("api-token");

                    const status =
                        document.querySelector(
                            "[data-copy-status]"
                        );

                    try {
                        await navigator.clipboard.writeText(
                            input.value
                        );

                        status.textContent = "Clave copiada.";

                    } catch {
                        input.select();

                        status.textContent =
                            "Seleccionamos la clave. " +
                            "Cópiala con Ctrl+C " +
                            "o manteniendo pulsado.";
                    }
                }
            );
        }
    );
})();