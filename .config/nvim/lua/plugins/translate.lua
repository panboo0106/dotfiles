-- Immersive line-by-line translation plugin (panboo0106/my-plugins)
-- Renders non-destructive virt_lines below each translatable line in Markdown / plain text.
-- Engine types: "http" (default, OpenAI-compatible API) | "cli" (local AI CLI) | "google" (free Google Translate).
--
-- Unified HTTP environment variables (loaded from ~/.zshrc.private):
--   NVIM_TRANSLATE_API_KEY   (required for http engine)
--   NVIM_TRANSLATE_BASE_URL  (optional, default https://api.openai.com/v1)
--   NVIM_TRANSLATE_MODEL     (optional, default gpt-4o-mini)
--   NVIM_TRANSLATE_THINK     (optional, "false" | "true", default false)

return {
  {
    "panboo0106/my-plugins",
    url = "git@github.com:panboo0106/my-plugins.git",
    enabled = not vim.g.vscode,
    lazy = true,
    cmd = {
      "ImmersiveTranslateToggle",
      "ImmersiveTranslateOn",
      "ImmersiveTranslateOff",
      "ImmersiveTranslateRefresh",
      "ImmersiveTranslateEngine",
      "ImmersiveTranslateStatus",
    },
    keys = {
      { "<leader>ki", "<cmd>ImmersiveTranslateToggle<cr>", desc = "Immersive Translate: 开关" },
      { "<leader>kI", "<cmd>ImmersiveTranslateEngine<cr>", desc = "Immersive Translate: 切换引擎" },
    },
    opts = {
      -- "http" | "cli" | "google"
      engine = "http",
      target_lang = "zh-CN",
      think = false,
      fallback_to_google = true,
      context = {
        enabled = true,
        before = 3,
        after = 2,
      },
      http = {
        -- api_key  -> env NVIM_TRANSLATE_API_KEY
        -- base_url -> env NVIM_TRANSLATE_BASE_URL
        -- model    -> env NVIM_TRANSLATE_MODEL
        -- think    -> env NVIM_TRANSLATE_THINK (inherits top-level think=false)
      },
      cli = {
        provider = "auto", -- "auto" (claude -> codex) | "claude" | "codex"
        claude = {
          bin = "claude",
          model = "haiku",
          effort = "low",
        },
        codex = {
          bin = "codex",
          model = nil,
          reasoning_effort = "low",
          ignore_user_config = true,
        },
      },
    },
    config = function(_, opts)
      require("immersive_translate").setup(opts)
    end,
  },
  {
    "folke/which-key.nvim",
    optional = true,
    opts = {
      spec = {
        { "<leader>ki", icon = { icon = "󰗊", color = "cyan" } },
        { "<leader>kI", icon = { icon = "󰒓", color = "cyan" } },
      },
    },
  },
}
