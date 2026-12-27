import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./src/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: {
    extend: {
      colors: {
        twiggy: {
          ink: "#18332d",
          leaf: "#276749",
          cream: "#f6f7ef",
        },
      },
    },
  },
  plugins: [],
};

export default config;
